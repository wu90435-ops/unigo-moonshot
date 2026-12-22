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

from line_login import MEMBER_COOKIE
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
<section id="member-booking-content" aria-label="站內預約">
<nav class="member-switch" aria-label="預約類型">
<a href="{{ url_for('.booking', view='flex', day=day) }}" {% if view == 'flex' %}aria-current="page"{% endif %}>每日課程</a>
<a href="{{ url_for('.booking', view='rental', day=day) }}" {% if view == 'rental' %}aria-current="page"{% endif %}>預約球位</a>
</nav>
{% if error %}<p role="alert">{{ error }}</p>{% endif %}
{% if success %}<p role="status">{{ success }}</p>{% endif %}
{% if not member %}<section class="panel"><p>請使用 LINE 登入並完成會員綁定，即可查詢時段與預約。</p>
<a href="/member/line">前往會員中心</a></section>
{% else %}
<form method="get" action="{{ url_for('.booking') }}" class="panel">
<input type="hidden" name="view" value="{{ view }}">
<label>日期<input name="day" type="date" min="{{ today }}" value="{{ day }}" required></label>
{% if view == 'rental' %}<label>預約時數<input name="hours" type="number" min="1" max="8" value="{{ hours }}" required></label>{% endif %}
<div><button type="submit">查看時段</button></div></form>
{% if view == 'flex' %}
<section class="panel"><h2>彈性團班</h2><p>每次使用月費方案 1 堂，或扣 9 點。</p>
{% for item in classes %}
<article class="daily-class"><div class="class-time">{{ item.start }}<span>{{ item.end }}</span></div>
<div><h3>彈性團班</h3><p>{{ item.court }} · 剩餘 {{ item.remaining }} 位</p>
{% if item.is_open and (item.mine or item.remaining) %}
<form method="post" action="{{ submit_url }}">
<input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="class_id" value="{{ item.id }}">
<input type="hidden" name="action" value="{{ 'cancel' if item.mine else 'book' }}">
<div><button class="primary" type="submit">{{ '取消報名' if item.mine else '預約彈性團班' }}</button></div>
</form>
{% elif item.mine %}<p>已報名</p>
{% elif item.is_open %}<p>已額滿</p>{% else %}<p>已截止</p>{% endif %}
</div></article>{% else %}<p>這天沒有開放的彈性團班。</p>{% endfor %}
<p>開始前至少 24 小時取消，額度會退回。</p></section>
{% else %}
<section class="panel"><h2>場地預約</h2><p>可用有效計次券預約 1F-1、1F-2，每小時扣 1 點。</p>
{% if tickets and slots %}
<form method="post" action="{{ submit_url }}">
<input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="action" value="book">
<input type="hidden" name="id" value="{{ new_id }}">
<label>計次券<select name="ticket" required>{% for index, label in tickets %}<option value="{{ index }}">{{ label }}</option>{% endfor %}</select></label>
<label>場地與時段<select name="slot" required>{% for key, label in slots %}<option value="{{ key }}">{{ label }}</option>{% endfor %}</select></label>
<div><button class="primary" type="submit">確認預約並扣券</button></div></form>
{% elif not tickets %}<p>所選日期沒有適用且餘額足夠的計次券。</p>
{% else %}<p>所選日期及時數沒有空位。</p>{% endif %}</section>
{% if rentals %}<section class="panel"><h2>即將到來的球位預約</h2>
{% for item in rentals %}<form method="post" action="{{ submit_url }}" class="row">
<input type="hidden" name="csrf" value="{{ csrf }}"><input type="hidden" name="action" value="cancel">
<input type="hidden" name="id" value="{{ item.id }}"><p>{{ item.date }} · {{ item.court }} · {{ item.start }}–{{ item.end }}</p>
<div><button type="submit">取消預約</button></div></form>{% endfor %}
<p>開始前至少 24 小時取消，額度會退回原券。</p></section>{% endif %}
{% endif %}{% endif %}
<p><a href="/member/shop">返回票卡</a> · <a href="/member/line">會員中心與預約紀錄</a></p>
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
    view = "rental" if request.args.get("view") == "rental" else "flex"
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
    if not token:
        return render_template_string(PAGE, **context), 403 if request.method == "POST" else 200
    csrf = sha256(("unigo-reservation:" + token).encode()).hexdigest()
    writing = request.method == "POST"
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
            linked = db.execute(member_query + (" for update of member" if writing else ""), (token,)).fetchone()
            if not linked:
                return render_template_string(PAGE, **context), 403 if writing else 200
            source_id, member = linked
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
        if item.get("registryMember") == source_id and item.get("kind") == "場租" and begins(item) > now:
            rentals.append(dict(id=item["id"], date=item["date"], court=COURTS[item["court"]],
                                start=clock(item["start"]), end=clock(item["end"])))
    tickets, slots = rental_options(items, member, day, hours, now)
    success = {"booked": "預約成功。", "cancelled": "預約已取消。"}.get(request.args.get("result")) if not error else None
    context.update(member=True, csrf=csrf, new_id=uuid4(), classes=classes, rentals=rentals, tickets=tickets, slots=slots)
    return render_template_string(PAGE, error=error, success=success, **context), status
