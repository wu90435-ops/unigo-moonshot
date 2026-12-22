"""Self-service reservations for members with a verified LINE account."""

from copy import deepcopy
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import json
import os
from secrets import compare_digest
from uuid import uuid4

from flask import Blueprint, redirect, render_template_string, request, url_for
from psycopg import Error as DatabaseError

from line_login import MEMBER_COOKIE, member_history
from member_booking import apply_member_booking, ticket_days
from server import COURSE_POINTS, FLEX_DAYS, TAIPEI, append_booking_history, booking_snapshots, booking_store


reservations = Blueprint("member_reservations", __name__)
COURTS = ("1F-1", "1F-2", "VIP", "2F-1", "2F-2")

PAGE = """<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>會員預約｜UNIGO X MOONSHOT</title><link rel="stylesheet" href="/style.css"></head>
<body class="member-view">
<header><div class="brand">UNIGO X MOONSHOT</div></header>
<main><h1>預約</h1>
<section id="member-booking-content" class="reservation-layout" aria-label="站內預約">
<style>
.reservation-layout{display:grid;grid-template-columns:clamp(5.75rem,20vw,10rem) minmax(0,1fr);gap:clamp(.55rem,2vw,1rem);align-items:start}
.reservation-menu{display:grid;gap:.4rem;position:sticky;top:.75rem}
.reservation-menu a{display:block;padding:.58rem .45rem;border:1px solid #d8dfd6;border-radius:.65rem;background:white;color:#254533;text-align:center;text-decoration:none;font-weight:700;font-size:clamp(.81rem,2.5vw,1rem)}
.reservation-menu a[aria-current]{background:#e4efe4;border-color:#a8bea8;color:#193d27}
.reservation-body{min-width:0}
.reservation-body form,.reservation-body .panel{margin-bottom:.75rem}
.reservation-body select,.reservation-body input{min-width:0;max-width:100%}
@media(max-width:650px){.reservation-body form{grid-template-columns:minmax(0,1fr)}.reservation-body .panel{padding:.65rem}}
</style>
<nav class="reservation-menu" aria-label="預約選單">
<a href="{{ url_for('.booking', view='flex', day=day) }}" {% if view == 'flex' %}aria-current="page"{% endif %}>每日課程</a>
<a href="{{ url_for('.booking', view='rental', day=day) }}" {% if view == 'rental' %}aria-current="page"{% endif %}>預約球位</a>
<a href="{{ url_for('.booking', view='history') }}" {% if view == 'history' %}aria-current="page"{% endif %}>預約紀錄</a>
</nav>
<div class="reservation-body">
{% if error %}<p role="alert">{{ error }}</p>{% endif %}
{% if success %}<p role="status">{{ success }}</p>{% endif %}
{% if view == 'history' %}
<section class="panel"><h2>預約紀錄</h2>
{% if not member %}<p><a href="/member/line">LINE 登入與綁定</a>後可查看自己的預約。</p>
{% else %}
{% for item in history %}<article class="row"><strong>{{ item.date }} · {{ item.kind }}</strong>
<p>{{ item.court }} · {{ item.start }}–{{ item.end }} · {{ item.status }}</p></article>
{% else %}<p>目前沒有預約紀錄。</p>{% endfor %}
{% endif %}</section>
{% elif available %}
<form method="get" action="{{ url_for('.booking') }}" class="panel" data-booking-filters>
<input type="hidden" name="view" value="{{ view }}">
<label>日期<input name="day" type="date" min="{{ today }}" value="{{ day }}" required></label>
{% if view == 'rental' %}<label>預約時數<select name="hours">{% for count in range(1,9) %}
<option value="{{ count }}" {% if hours == count %}selected{% endif %}>{{ count }} 小時</option>{% endfor %}</select></label>{% endif %}
<div><button type="submit">查看時段</button></div></form>
{% if view == 'flex' %}
<section class="panel"><h2>彈性團班</h2><p>每次使用月費方案 1 堂，或扣 9 點。</p>
{% for item in classes %}
<article class="daily-class"><div class="class-time">{{ item.start }}<span>{{ item.end }}</span></div>
<div><h3>彈性團班</h3><p>{{ item.court }} · 剩餘 {{ item.remaining }} 位</p>
{% if member and item.is_open and (item.mine or item.remaining) %}
<form method="post" action="{{ submit_url }}">
<input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="class_id" value="{{ item.id }}">
<input type="hidden" name="action" value="{{ 'cancel' if item.mine else 'book' }}">
<div><button class="primary" type="submit">{{ '取消報名' if item.mine else '預約彈性團班' }}</button></div>
</form>
{% elif item.mine %}<p>已報名</p>
{% elif not item.is_open %}<p>已截止</p>
{% elif not item.remaining %}<p>已額滿</p>
{% else %}<p><a href="/member/line">LINE 登入與綁定</a>後可報名。</p>{% endif %}
</div></article>{% else %}<p>這天沒有開放的彈性團班。</p>{% endfor %}
<p>開始前至少 24 小時取消，額度會退回。</p></section>
{% else %}
<section class="panel"><h2>場地預約</h2><p>可用有效計次券預約 1F-1、1F-2，每小時扣 1 點。</p>
{% if slots %}
<form method="post" action="{{ submit_url }}">
<input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="action" value="book">
<input type="hidden" name="id" value="{{ new_id }}">
<label>場地與時段<select name="slot" required><option value="">請選擇場地與時段</option>{% for key, label in slots %}<option value="{{ key }}">{{ label }}</option>{% endfor %}</select></label>
{% if member and tickets %}
<label>計次券<select name="ticket" required>{% for index, label in tickets %}<option value="{{ index }}">{{ label }}</option>{% endfor %}</select></label>
<div><button class="primary" type="submit">確認預約並扣券</button></div>
{% endif %}</form>
{% if not member %}<p><a href="/member/line">LINE 登入與綁定</a>後可送出預約。</p>
{% elif not tickets %}<p>可先選時段查看。所選日期沒有適用且餘額足夠的計次券，暫時無法送出。</p>{% endif %}
{% else %}<p>所選日期及時數沒有空位，請換一天或調整時數。</p>{% endif %}</section>
{% if rentals %}<section class="panel"><h2>即將到來的球位預約</h2>
{% for item in rentals %}<form method="post" action="{{ submit_url }}" class="row">
<input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="action" value="cancel">
<input type="hidden" name="id" value="{{ item.id }}"><p>{{ item.date }} · {{ item.court }} · {{ item.start }}–{{ item.end }}</p>
<div><button type="submit">取消預約</button></div></form>{% endfor %}
<p>開始前至少 24 小時取消，額度會退回原券。</p></section>{% endif %}
{% endif %}{% endif %}
</div>
</section></main></body></html>"""


def begins(item):
    return datetime.combine(date.fromisoformat(item["date"]), time.min, TAIPEI) + timedelta(hours=item["start"])


def clock(hour):
    return f"{round(hour * 60) // 60:02d}:{round(hour * 60) % 60:02d}"


def class_roster(item):
    return item.get("registryStudents") or []


def active_flex(item, source_id):
    return next((entry for entry in reversed(item.get("registryFlex", []))
                 if entry["source"] == source_id and not entry.get("cancelled")), None)


def flex_credits(state, source_id, day):
    """Use confirmed member orders and account for bookings even if cancelled late."""
    spent = {}
    for item in state["items"]:
        for entry in item.get("registryFlex", []):
            if entry["source"] == source_id and not entry.get("refunded"):
                for order_id, product, value in entry["allocations"]:
                    spent[(order_id, product)] = spent.get((order_id, product), 0) + value
    lots = []
    for order in state.get("checkoutOrders", []):
        if order.get("registryMember") != source_id or not order.get("confirmedAt") or order.get("refunds"):
            continue
        paid = date.fromisoformat(order["confirmedAt"][:10])
        for product in order["ids"]:
            if product in FLEX_DAYS:
                end = paid + timedelta(days=FLEX_DAYS[product] - 1)
                if paid <= day <= end:
                    key = order["id"], product
                    lots.append((end, key[0], product, COURSE_POINTS[product] - spent.get(key, 0)))
    need, allocations = 9, []
    monthly = None
    for _, order_id, product, balance in sorted(lots):
        if product == "flex-monthly":
            if balance >= 9:
                monthly = monthly or [[order_id, product, 9]]
                if need == 9:
                    return monthly
            continue
        amount = min(need, max(0, balance))
        if amount:
            allocations.append([order_id, product, amount])
            need -= amount
        if need == 0:
            return allocations
    return monthly


def reserve_flex(state, member, source_id, form, now):
    item = next((entry for entry in state["items"] if entry.get("id") == form.get("class_id")), None)
    if not item or item.get("kind") != "彈性團班" or item.get("cancelledAt"):
        return "這堂彈性團班目前無法預約。", 404
    start = begins(item)
    if start <= now:
        return "課程已開始。", 409
    enrollment = active_flex(item, source_id)
    action = form.get("action")
    if action == "cancel":
        if enrollment:
            enrollment.update(cancelled=now.isoformat(), refunded=start - now >= timedelta(hours=24))
            item["registryStudents"] = [student for student in class_roster(item) if student["sourceId"] != source_id]
        return None, 200
    if action != "book":
        return "請選擇預約或取消。", 400
    if enrollment:
        return None, 200
    if any(student["sourceId"] == source_id for student in class_roster(item)):
        return "你已在這堂課的學員名單內。", 409
    if len(class_roster(item)) + len(item.get("students", [])) >= min(item.get("capacity", 4), 4):
        return "名額已滿。", 409
    allocations = flex_credits(state, source_id, start.date())
    if not allocations:
        return "上課日須有已確認付款的彈性團班月費方案 1 堂，或至少 9 點。", 409
    item.setdefault("registryFlex", []).append({"source": source_id, "allocations": allocations})
    item.setdefault("registryStudents", []).append({"sourceId": source_id, "name": member.get("name") or "會員"})
    return None, 200


def rental_options(items, member, day, hours, now):
    tickets = []
    for index, ticket in enumerate(member.get("tickets") or []):
        expiry = ticket_days(ticket)
        remaining = str(ticket.get("remaining", ""))
        if expiry and expiry >= day and remaining.isascii() and remaining.isdigit() and int(remaining) >= hours:
            tickets.append((index, f"{ticket['ticket']} · 剩 {remaining} 點"))
    slots = []
    if day.weekday() == 6:
        return tickets, slots
    opening, closing = (11, 19) if day.weekday() == 5 else (13, 21)
    for court in (0, 1):
        for start in range(opening, closing - hours + 1):
            end = start + hours
            if datetime.combine(day, time(start), TAIPEI) <= now or any(
                item.get("date") == day.isoformat() and not item.get("cancelledAt") and item["court"] == court
                and start < item["end"] and end > item["start"] for item in items
            ):
                continue
            slots.append((f"{court}/{start}", f"{COURTS[court]} · {clock(start)}–{clock(end)}"))
    return tickets, slots


def reserve_rental(state, member, source_id, form, day, hours, now):
    body = {"action": form.get("action"), "id": form.get("id"), "date": day.isoformat()}
    if body["action"] == "book":
        try:
            court, start = map(int, form.get("slot", "").split("/"))
            body.update(court=court, start=start, hours=hours, ticket=int(form.get("ticket", "")))
        except ValueError:
            return "請選擇票券、場地與時段。", 400
    status, error = apply_member_booking(state, member, source_id, body, now, self_service=True)
    return error, status


@reservations.route("/member/booking", methods=["GET", "POST"])
def booking():
    now = datetime.now(TAIPEI)
    today = now.date()
    requested = request.args.get("view")
    view = requested if requested in ("rental", "history") else "flex"
    try:
        day = date.fromisoformat(request.args.get("day", today.isoformat()))
        hours = int(request.args.get("hours", "1"))
        if day < today or not 1 <= hours <= 8:
            raise ValueError
    except ValueError:
        return redirect(url_for(".booking", view=view), 303)
    context = dict(view=view, day=day, today=today, hours=hours, member=None,
                   submit_url=url_for(".booking", view=view, day=day, hours=hours))
    token = request.cookies.get(MEMBER_COOKIE)
    writing = request.method == "POST"
    if writing and (not token or view == "history"):
        return render_template_string(PAGE, error="請先登入並完成會員綁定。", **context), 403
    if not token and view == "history":
        return render_template_string(PAGE, **context)
    csrf = sha256(("unigo-reservation:" + token).encode()).hexdigest() if token else ""

    if writing and not compare_digest(request.form.get("csrf", "").encode(), csrf.encode()):
        return render_template_string(PAGE, error="工作階段已改變，請重新載入後再預約。", **context), 403
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        return render_template_string(PAGE, error="預約服務暫時無法連線。", **context), 503
    error, status = None, 200
    try:
        with booking_store(None, db_url, write=writing) as (db, table, placeholder, lock):
            row = db.execute(f"select version, data from {table} where id=1{lock}").fetchone()
            if not row:
                return render_template_string(PAGE, error="目前沒有可用的預約資料。", **context), 503
            member_query = """
                select member.source_id, member.record from unigo_members.line_sessions session
                join unigo_members.line_bindings binding using (channel_id, line_subject)
                join unigo_members.imported_members member using (source_id)
                where session.session_token=%s and session.expires_at > now()
            """
            linked = db.execute(member_query + (" for update of member" if writing else ""), (token,)).fetchone() if token else None
            if not linked and writing:
                return render_template_string(PAGE, error="請先登入並完成會員綁定。", **context), 403
            source_id, member = linked or (None, {})
            if view == "history":
                history = []
                if linked:
                    records, _ = member_history(db, source_id)
                    for item in sorted(records, key=lambda item: (item["date"], item["start"]), reverse=True):
                        court = item.get("court")
                        history.append(dict(date=item["date"], kind=item["kind"],
                                            court=COURTS[court] if type(court) is int and 0 <= court < len(COURTS) else "—",
                                            start=clock(item["start"]), end=clock(item["end"]),
                                            status="已取消" if item.get("cancelledAt") or item.get("memberCancelledFlex")
                                            else "已預約" if begins(item) > now else "時段已結束"))
                return render_template_string(PAGE, **{**context, "member": bool(linked), "history": history})
            version, data = row
            state = json.loads(data)
            if writing:
                before = deepcopy(booking_snapshots(state["items"]))
                if view == "rental":
                    error, status = reserve_rental(state, member, source_id, request.form, day, hours, now)
                else:
                    error, status = reserve_flex(state, member, source_id, request.form, now)
                if not error:
                    if booking_snapshots(state["items"]) != before:
                        append_booking_history(state, before)
                        if view == "rental":
                            db.execute("update unigo_members.imported_members set record=%s::jsonb where source_id=%s",
                                       (json.dumps(member, ensure_ascii=False), source_id))
                        db.execute(f"update {table} set version={placeholder}, data={placeholder} where id=1",
                                   (version + 1, json.dumps(state, ensure_ascii=False)))
                    result = "cancelled" if request.form.get("action") == "cancel" else "booked"
                    return redirect(url_for(".booking", view=view, day=day, hours=hours, result=result), 303)
    except DatabaseError:
        return render_template_string(PAGE, error="暫時無法確認預約。請查看預約紀錄後再試。", **context), 503
    items = state["items"]
    classes, rentals = [], []
    for item in sorted(items, key=lambda item: (item["date"], item["start"])):
        if item.get("cancelledAt"):
            continue
        if item.get("kind") == "彈性團班" and item["date"] == day.isoformat():
            classes.append(dict(id=item["id"], start=clock(item["start"]), end=clock(item["end"]),
                                court=COURTS[item["court"]], is_open=begins(item) > now,
                                remaining=max(0, min(item.get("capacity", 4), 4) - len(class_roster(item))
                                              - len(item.get("students", []))),
                                mine=active_flex(item, source_id) is not None))
        if source_id and item.get("registryMember") == source_id and item.get("kind") == "場租" and begins(item) > now:
            rentals.append(dict(id=item["id"], date=item["date"], court=COURTS[item["court"]],
                                start=clock(item["start"]), end=clock(item["end"])))
    tickets, slots = rental_options(items, member, day, hours, now)
    success = {"booked": "預約成功。", "cancelled": "預約已取消。"}.get(request.args.get("result")) if not error else None
    context.update(available=True, member=bool(linked), csrf=csrf, new_id=uuid4(), classes=classes, rentals=rentals, tickets=tickets, slots=slots)
    return render_template_string(PAGE, error=error, success=success, **context), status
