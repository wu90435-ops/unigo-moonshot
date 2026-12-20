"""Apply imported-ticket bookings to a locked member record and schedule."""

from datetime import date, datetime, time, timedelta
import re
from uuid import UUID

from server import TAIPEI


def ticket_days(ticket):
    label = str(ticket.get("ticket", "")).strip()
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


def apply_member_booking(state, member, source_id, body, now):
    try:
        booking_id = str(UUID(str(body["id"])))
    except (KeyError, ValueError):
        return 400, "預約編號有誤。"
    items = state["items"]
    existing = next((item for item in items if item["id"] == booking_id), None)
    if existing and existing.get("registryMember") != source_id:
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
            ticket = member["tickets"][existing["registryTicket"]]
            ticket["remaining"] = str(int(ticket["remaining"]) + refund)
        existing.update(cancelledAt=now.isoformat(timespec="seconds"), refundedPoints=refund)
        return 200, None

    if body.get("action") != "book":
        return 400, "請選擇預約或取消。"
    if existing:
        return 200, None
    try:
        day = date.fromisoformat(body["date"])
        court, start, hours, index = (body[key] for key in ("court", "start", "hours", "ticket"))
        if any(type(value) is not int for value in (court, start, hours, index)):
            raise ValueError
        if not 1 <= hours <= 8 or not 0 <= index < len(member["tickets"]):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return 400, "請確認球道、日期、時段和票券。"
    if court not in (0, 1):
        return 409, "這張計次券僅可用於 1F-1、1F-2。"
    opening, closing = (11, 19) if day.weekday() == 5 else (13, 21)
    end = start + hours
    if day.weekday() == 6 or not opening <= start < end <= closing:
        return 409, "請選擇球道營業時間內的整點時段。"
    ticket = member["tickets"][index]
    expiry = ticket_days(ticket)
    if expiry is None or day > expiry:
        return 409, "所選計次券在預約日期無效。"
    try:
        balance = int(ticket["remaining"])
    except (KeyError, TypeError, ValueError):
        return 409, "這張券的剩餘次數需要核對。"
    if balance < hours:
        return 409, "這張計次券的剩餘次數不足。"
    if any(not item.get("cancelledAt") and item["date"] == day.isoformat()
           and item["court"] == court and start < item["end"] and end > item["start"]
           and item["kind"] != "暫停自助預約" for item in items):
        return 409, "所選球道已有排程，請改選時段。"
    ticket["remaining"] = str(balance - hours)
    items.append(dict(id=booking_id, kind="場租", date=day.isoformat(), court=court, start=start, end=end,
                      registryMember=source_id, registryTicket=index, registryName=member["name"],
                      cost=hours, payment="registry-ticket", bookingSource="desk",
                      recordedAt=now.isoformat(timespec="seconds")))
    return 200, None
