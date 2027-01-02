"""Apply imported-ticket bookings to a locked member record and schedule."""

from datetime import date, datetime, time, timedelta
import json
import re
from uuid import UUID

from server import TAIPEI


CUP_TICKET = "會員盃獨家優惠"
MEMBER_COURT_RATES = {0: 1, 1: 1, 2: 3}


def ticket_days(ticket):
    label = str(ticket.get("ticket", "")).strip()
    if label == CUP_TICKET or ticket.get("product") in ("monthly-6", "quarterly-8", "monthly-10"):
        return ticket_expiry(ticket.get("expiry"))
    if not re.fullmatch(r"(?:20|40|60|100)\s*小時\s*/\s*一年(?:半)?", label):
        return None
    return ticket_expiry(ticket.get("expiry"))


def ticket_expiry(value):
    if not isinstance(value, str):
        return None
    try:
        return date(*(int(part) for part in re.split(r"[-/]", value.strip())))
    except (TypeError, ValueError):
        return None


def rental_ticket_choices(member, day, base_cost):
    for index, ticket in enumerate(member.get("tickets") or []):
        end = ticket_days(ticket)
        remaining = str(ticket.get("remaining"))
        if not end or end < day or str(ticket.get("valid_from") or "") > day.isoformat():
            continue
        if remaining.isascii() and remaining.isdigit() and int(remaining) > 0:
            half_hour = ticket["ticket"].strip() == CUP_TICKET
            cost = base_cost * 2 if half_hour else base_cost
            yield index, ticket, int(remaining), cost


def extend_ticket_expiry(member, index, expected, expiry, reason, now):
    tickets = member.get("tickets") or []
    if not 0 <= index < len(tickets):
        return 404, "找不到這張票券。"
    ticket = tickets[index]
    if ticket != expected:
        return 409, "票券資料已有變更，請重新確認後再儲存。"
    current = ticket_expiry(ticket.get("expiry"))
    if ticket.get("expiry") and not current:
        return 409, "原到期日格式需要核對，請先確認票券資料。"
    if expiry < now.date() or (current and expiry <= current):
        return 400, "新到期日須為今天或之後，並晚於原到期日。"
    member.setdefault("ticket_expiry_history", []).append({
        "ticket_index": index,
        "ticket": ticket.get("ticket"),
        "previous_expiry": ticket.get("expiry"),
        "new_expiry": expiry.isoformat(),
        "reason": reason,
        "changed_at": now.isoformat(timespec="seconds"),
    })
    ticket["expiry"] = expiry.isoformat()
    return 200, None


def apply_member_booking(state, member, source_id, body, now, *, self_service=False):
    try:
        booking_id = str(UUID(str(body["id"])))
    except (KeyError, ValueError):
        return 400, "預約編號有誤。"
    items = state["items"]
    existing = next((item for item in items if item["id"] == booking_id), None)
    if existing and (existing.get("registryMember") != source_id or existing.get("kind") != "場租"):
        return 409, "預約編號已使用。"

    if body.get("action") == "cancel":
        if not existing:
            return 404, "找不到這筆會員預約。"
        if existing.get("cancelledAt"):
            return 200, None
        starts = datetime.combine(date.fromisoformat(existing["date"]), time(existing["start"]), TAIPEI)
        if starts <= now:
            return 409, "預約已開始。"
        refund = existing["cost"] if starts - now >= timedelta(hours=24) else 0
        if refund:
            for i, used in existing.get("registryAllocations", [[existing["registryTicket"], refund]]):
                ticket = member["tickets"][i]
                ticket["remaining"] = str(int(ticket["remaining"]) + used)
        existing.update(cancelledAt=now.isoformat(timespec="seconds"), refundedPoints=refund)
        return 200, None

    if body.get("action") != "book":
        return 400, "請選擇預約或取消。"
    payment = body.get("payment", "registry-ticket")
    pos = payment == "pos-cash"
    if payment not in ("registry-ticket", "pos-cash") or (pos and (self_service or "ticket" in body)):
        return 400, "請確認付款方式。"
    if existing:
        if existing.get("payment") != payment:
            return 409, "這筆預約已有其他付款方式，請重新查詢。"
        return 200, None
    try:
        day = date.fromisoformat(body["date"])
        court, start, hours = (body[key] for key in ("court", "start", "hours"))
        index = body.get("ticket")
        if any(type(value) is not int for value in (court, start, hours)):
            raise ValueError
        if not 1 <= hours <= 8 or (not pos and (type(index) is not int or not 0 <= index < len(member["tickets"]))):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return 400, "請確認球道、日期、時段和票券。"
    rates = MEMBER_COURT_RATES if self_service else {0: 1, 1: 1}
    if court not in rates:
        return 409, "所選場地不適用這張計次券。"
    base_cost = hours * rates[court]
    opening, closing = (11, 19) if day.weekday() == 5 else (13, 21)
    end = start + hours
    if day.weekday() == 6 or not opening <= start < end <= closing:
        return 409, "請選擇球道營業時間內的整點時段。"
    if self_service and datetime.combine(day, time(start), TAIPEI) <= now:
        return 409, "請選擇尚未開始的時段。"
    cost = 0
    if not pos:
        for i, ticket, balance, cost in rental_ticket_choices(member, day, base_cost):
            if i == index:
                break
        else:
            return 409, "所選計次券在預約當天無法使用，請重新選券。"
        if balance < cost:
            return 409, "所選計次券餘額不足，請改選其他券或縮短時數。"
    if any(not item.get("cancelledAt") and item["date"] == day.isoformat()
           and item["court"] == court and start < item["end"] and end > item["start"]
           and (self_service or item["kind"] != "暫停自助預約") for item in items):
        return 409, "所選球道已有排程，請改選時段。"
    if not pos:
        ticket["remaining"] = str(balance - cost)
    items.append(dict(id=booking_id, kind="場租", date=day.isoformat(), court=court, start=start, end=end,
                      registryMember=source_id, registryTicket=index, registryAllocations=[] if pos else [[index, cost]], registryName=member["name"],
                      cost=cost, payment=payment, bookingSource="member" if self_service else "desk",
                      recordedAt=now.isoformat(timespec="seconds")))
    return 200, None


def lesson_ticket_choices(member, lesson):
    """Return course tickets usable on the lesson date, retaining the original ticket index."""
    kind = lesson["kind"]
    labels = ("團體課", "團班") if kind == "團體課" else (kind,)
    if kind == "彈性團班":
        return []
    day = date.fromisoformat(lesson["date"])
    choices = []
    for index, ticket in enumerate(member.get("tickets") or []):
        name = str(ticket.get("ticket") or "")
        expiry = ticket_expiry(ticket.get("expiry"))
        if not any(label in name for label in labels) or "彈性團班" in name:
            continue
        if not str(ticket.get("remaining") or "").isdigit() or int(ticket["remaining"]) < 1:
            continue
        if ticket.get("expiry") and (expiry is None or expiry < day):
            continue
        coach_names = ("叢宇", "震宇", "Lenna")
        named = [i for i, coach_name in enumerate(coach_names) if coach_name.lower() in name.lower()]
        if (named and lesson.get("coach") not in named) or str(ticket.get("valid_from") or "") > lesson["date"]:
            continue
        choices.append((index, name))
    return sorted(choices, key=lambda pair: ticket_expiry(member["tickets"][pair[0]].get("expiry")) or date.max)


def charge_registry_lesson(db, state, lesson_id, source_id, index, name, actor, now, coach=None):
    """Charge once per lesson and student while the caller holds the schedule row lock."""
    lesson = next((item for item in state["items"] if item.get("id") == lesson_id), None)
    if (not lesson or (coach is not None and lesson.get("coach") != coach)
            or not any(student.get("sourceId") == source_id for student in lesson.get("registryStudents") or [])):
        return 404, "找不到這位學員的課程。"
    day = date.fromisoformat(lesson["date"])
    end = datetime.combine(day, time.min, TAIPEI) + timedelta(hours=lesson["end"])
    if lesson.get("cancelledAt") or now < end:
        return 400, "課程已取消或尚未結束，無法扣堂。"
    if source_id in (lesson.get("registryCharges") or {}):
        return 409, "這位學員已扣堂。"
    row = db.execute("select record from unigo_members.imported_members where source_id=%s for update",
                     (source_id,)).fetchone()
    if not row:
        return 404, "找不到這位學員。"
    member = row[0]
    if any(entry.get("lesson_id") == lesson_id for entry in member.get("lesson_charges") or []):
        return 409, "這位學員已扣堂。"
    choices = lesson_ticket_choices(member, lesson)
    if (index, name) not in choices:
        return 400, "這張課券不適用或堂數不足，請重新選擇。"
    # VIP and training packages can fund distinct services. Use the chosen
    # service class, then enforce earliest expiry on the server.
    def service_class(label):
        return ("vip" in label.lower(), "培訓" in label, "anson" in label.lower())
    index, name = next(pair for pair in choices if service_class(pair[1]) == service_class(name))
    ticket = member["tickets"][index]
    if ticket.get("product") == "adult-group" and not ticket.get("expiry"):
        ticket["expiry"] = (day + timedelta(days=83-day.weekday())).isoformat()
    remaining = int(ticket["remaining"]) - 1
    ticket["remaining"] = str(remaining)
    entry = dict(lesson_id=lesson_id, lesson_date=lesson["date"], kind=lesson["kind"],
                 ticket=name, ticket_index=index, remaining=remaining, charged_at=now.isoformat(timespec="seconds"), actor=actor)
    member.setdefault("lesson_charges", []).append(entry)
    lesson.setdefault("registryCharges", {})[source_id] = entry
    db.execute("update unigo_members.imported_members set record=%s::jsonb where source_id=%s",
               (json.dumps(member, ensure_ascii=False), source_id))
    return 200, None
