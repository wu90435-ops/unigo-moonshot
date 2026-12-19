"""Server-rendered coach workspace with scoped schedule updates."""

import json
import os
import re
from datetime import date, datetime
from urllib.parse import urlsplit

from flask import redirect, render_template_string, request
from markupsafe import Markup
from psycopg import Error as DatabaseError

from server import TAIPEI, append_booking_history, booking_snapshots, booking_store

COACHES = ("叢宇教練", "震宇教練", "Lenna 教練")
COURTS = ("1F-1", "1F-2", "VIP", "2F-1", "2F-2")
LESSONS = {"一對一", "一對二", "團體課", "彈性團班"}
CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


def clock(hour):
    minutes = round(hour * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def update_coach_schedule(state, coach, values, now):
    if values.get("action") == "availability":
        day, start, end = (values.get(key, "") for key in ("date", "start", "end"))
        try:
            valid_date = date.fromisoformat(day).isoformat() == day
        except ValueError:
            valid_date = False
        if not valid_date or day < now.date().isoformat() or not (
            CLOCK.fullmatch(start) and CLOCK.fullmatch(end) and start < end
        ):
            return "請輸入有效的日期和可上課時段。"
        state.setdefault("availability", {})[f"{coach}/{day}"] = [start, end]
        return None
    if values.get("action") != "court" or values.get("court") not in tuple(map(str, range(len(COURTS)))):
        return "請選擇有效的場地。"
    items = state.get("items", [])
    booking = next((item for item in items if item.get("id") == values.get("id")
                    and item.get("coach") == coach and item.get("kind") in LESSONS), None)
    if not booking or booking.get("cancelledAt"):
        return "這堂課目前無法更換場地。"
    if f'{booking["date"]}T{clock(booking["start"])}' <= now.strftime("%Y-%m-%dT%H:%M"):
        return "已開始的課程無法更換場地。"
    court = int(values["court"])
    if any(item is not booking and not item.get("cancelledAt")
           and item.get("kind") != "暫停自助預約"
           and item.get("court") == court and item.get("date") == booking["date"]
           and item["start"] < booking["end"] and booking["start"] < item["end"] for item in items):
        return "這個場地已有排程，請選其他場地。"
    booking["court"] = court
    return None


PAGE = """<!doctype html><html lang="zh-Hant"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{ title }}｜UNIGO X MOONSHOT</title><link rel="stylesheet" href="/style.css">
<style>
.staff-nav{display:flex;flex-wrap:wrap;gap:16px;align-items:center;margin-bottom:16px}
.staff-grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.4fr);gap:16px}
.staff-grid>*{min-width:0}.staff-grid iframe{width:100%;height:80vh;min-height:480px;border:0}
.coach-picker{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px}
.coach-picker a{padding:6px 10px;border-radius:8px;background:#eef2e9;color:#233b2d}
.coach-picker a[aria-current=page]{background:#233b2d;color:white}
.coach-lessons{display:grid;gap:12px}.coach-lessons form{margin-top:10px}
@media(max-width:850px){.staff-grid{grid-template-columns:minmax(0,1fr)}}
</style><main>{{ body }}</main></html>"""

STAFF = """
<h1>工作台</h1>
<nav class="staff-nav" aria-label="工作台">
{% if coach %}<a href="#coach">課表</a>{% endif %}
{% if desk %}<a href="#desk">櫃檯</a>{% endif %}
<button id="staff-logout" type="button">登出</button><span id="logout-status" role="status"></span>
</nav>
<div class="{{ 'staff-grid' if coach and desk else '' }}">
{% if coach %}<section id="coach" class="panel"><h2>教練課表</h2>
<iframe style="width:100%;min-height:70vh;border:0" title="教練課表" src="/coach"></iframe></section>{% endif %}
{% if desk %}<section id="desk" class="panel"><h2>櫃檯</h2>
<iframe style="width:100%;min-height:70vh;border:0" title="櫃檯操作" src="/#desk-member-lookup"></iframe>
<p><a href="/">開啟完整櫃檯畫面</a></p></section>{% endif %}
</div>
<script>
document.querySelector('#staff-logout').addEventListener('click', async () => {
  try {
    const result = await fetch('/desk/session', {method:'DELETE'});
    if (result.ok) { location.replace('/desk/lookup'); return; }
  } catch {}
  document.querySelector('#logout-status').textContent='登出未完成，請再試一次。';
});
</script>"""

COACH = """
<h1>{{ name }}</h1>
{% if desk %}<nav class="coach-picker" aria-label="選擇教練">
{% for coach_name in coaches %}<a href="/coach?coach={{ loop.index0 }}"
{% if loop.index0 == coach %}aria-current="page"{% endif %}>{{ coach_name }}</a>{% endfor %}
</nav>{% endif %}
{% if notice %}<p role="status">{{ notice }}</p>{% endif %}
<section class="panel"><h2>可上課時段</h2>
<form method="post"><input type="hidden" name="action" value="availability">
<label>日期<input type="date" name="date" min="{{ today }}" required></label>
<label>開始<input type="time" name="start" required></label>
<label>結束<input type="time" name="end" required></label>
<button class="primary">儲存時段</button></form>
{% for day, window in availability %}<p>{{ day }}　{{ window[0] }}–{{ window[1] }}</p>{% endfor %}
</section>
<section class="panel coach-lessons"><h2>我的課表</h2>
{% for lesson in lessons %}
<article class="panel"><strong>{{ lesson.date }}　{{ lesson.kind }}</strong>
<p>{{ clock(lesson.start) }}–{{ clock(lesson.end) }}　{{ courts[lesson.court] if lesson.court in range(courts|length) else '' }}
{% if lesson.cancelledAt %}　已取消{% endif %}</p>
{% if not lesson.cancelledAt and lesson.date ~ 'T' ~ clock(lesson.start) > now %}
<form method="post"><input type="hidden" name="action" value="court">
<input type="hidden" name="id" value="{{ lesson.id }}">
<label>場地<select name="court">{% for court in courts %}<option value="{{ loop.index0 }}"
{% if lesson.court == loop.index0 %}selected{% endif %}>{{ court }}</option>{% endfor %}</select></label>
<button>更新場地</button></form>{% endif %}</article>
{% else %}<p>目前沒有課程。</p>{% endfor %}
</section>"""


def register_staff_workspace(app, cookie, desk_search, coach_access):
    @app.get("/staff")
    def staff_workspace():
        token = request.cookies.get(cookie)
        if not token:
            return redirect("/desk/lookup")
        desk_status, _ = desk_search(token, "")
        can_open_desk = desk_status == 200
        coach_status, coach = (200, None) if can_open_desk else coach_access(token)
        if not can_open_desk and coach is None:
            if max(desk_status, coach_status) >= 500:
                return "暫時無法確認工作台權限。", 503
            return redirect("/desk/lookup")
        body = render_template_string(STAFF, coach=can_open_desk or coach is not None, desk=can_open_desk)
        return render_template_string(PAGE, title="工作台", body=Markup(body))

    @app.route("/coach", methods=["GET", "POST"])
    def coach_workspace():
        token = request.cookies.get(cookie)
        desk_status, _ = desk_search(token, "")
        can_open_desk = desk_status == 200
        if can_open_desk:
            selected = request.args.get("coach", "0")
            if selected not in tuple(map(str, range(len(COACHES)))):
                return "請選擇有效的教練。", 400
            coach = int(selected)
        else:
            status, coach = coach_access(token)
            if coach is None:
                unavailable = max(desk_status, status) >= 500
                return ("暫時無法確認教練權限。" if unavailable else "請使用有教練或櫃檯權限的帳號登入工作台。",
                        503 if unavailable else 403)
        url = os.environ.get("DATABASE_URL")
        if not url:
            return "尚未設定資料庫。", 503
        write = request.method == "POST"
        if write:
            origin = urlsplit(request.headers.get("Origin", ""))
            if origin.scheme != "https" or origin.netloc != request.host:
                return "請從工作台送出變更。", 403
        now = datetime.now(TAIPEI)
        notice = "已儲存。" if request.args.get("saved") == "1" else ""
        error = None
        try:
            with booking_store(None, url, write=write) as (db, table, placeholder, lock):
                row = db.execute(f"select version,data from {table} where id=1{lock}").fetchone()
                if not row:
                    return "暫時無法讀取課表。", 503
                version, data = row
                state = json.loads(data)
                if write:
                    previous = booking_snapshots(state["items"])
                    error = update_coach_schedule(state, coach, request.form, now)
                    if not error:
                        append_booking_history(state, previous)
                        db.execute(f"update {table} set version={placeholder}, data={placeholder} where id=1",
                                   (version + 1, json.dumps(state, ensure_ascii=False)))
        except DatabaseError:
            return "暫時無法存取課表。", 503
        if write and not error:
            url = f"/coach?coach={coach}&saved=1" if can_open_desk else "/coach?saved=1"
            return redirect(url, code=303)
        lessons = sorted((item for item in state["items"] if item.get("coach") == coach
                          and item.get("kind") in LESSONS), key=lambda item: (item["date"], item["start"]),
                         reverse=True)
        availability = sorted((key.split("/", 1)[1], window)
                              for key, window in state.get("availability", {}).items()
                              if key.startswith(f"{coach}/") and key.split("/", 1)[1] >= now.date().isoformat())
        body = render_template_string(COACH, name=COACHES[coach], notice=error or notice, clock=clock,
                                      today=now.date().isoformat(), now=now.strftime("%Y-%m-%dT%H:%M"),
                                      courts=COURTS, lessons=lessons, availability=availability,
                                      desk=can_open_desk, coach=coach, coaches=COACHES)
        return render_template_string(PAGE, title="教練課表", body=Markup(body)), (
            400 if error else 200
        )
