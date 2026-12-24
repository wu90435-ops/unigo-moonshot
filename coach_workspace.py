"""Server-rendered coach workspace with scoped schedule updates."""

import json
import os
import re
from datetime import date, datetime, time, timedelta
from urllib.parse import urlencode, urlsplit
from uuid import UUID, uuid4, uuid5

from flask import redirect, render_template_string, request
from markupsafe import Markup
from psycopg import Error as DatabaseError

from member_booking import charge_registry_lesson, lesson_ticket_choices
from server import TAIPEI, append_booking_history, booking_snapshots, booking_store

COACHES = ("叢宇教練", "震宇教練", "Lenna 教練")
COURTS = ("開放打位A", "開放打位B", "VIP", "2F-1", "2F-2")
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
    action = values.get("action")
    if action not in ("court", "reschedule", "create") or values.get("court") not in map(str, range(len(COURTS))):
        return "請選擇有效的場地。"
    items = state["items"]
    booking = next((item for item in items if item.get("id") == values.get("id")), None)
    if action == "create":
        kind = values.get("kind")
        if kind not in LESSONS:
            return "請選擇課程類型。"
        try:
            identifier = str(UUID(values.get("id", "")))
        except ValueError:
            return "請重新整理後再預約。"
        if booking:
            return None if booking.get("coach") == coach else "預約編號已使用。"
        students = values.get("registry_students", [])
        count = len(students)
        if ((kind == "一對一" and count != 1) or (kind == "一對二" and count != 2)
                or (kind == "團體課" and count < 1) or (kind == "彈性團班" and count)):
            return "請依課程類型選擇學員。"
        duration = 2 if values.get("duration") == "2" else 1
    else:
        if (not booking or booking.get("coach") != coach or booking.get("kind") not in LESSONS
                or booking.get("cancelledAt") or booking.get("charged")):
            return "這堂課目前無法更動。"
        if f'{booking["date"]}T{clock(booking["start"])}' <= now.strftime("%Y-%m-%dT%H:%M"):
            return "已開始的課程無法更動。"
        duration = booking["end"] - booking["start"]

    day, start_text = values.get("date", ""), values.get("start", "")
    if action == "court":
        day, start_text = booking["date"], clock(booking["start"])
    try:
        valid_date = date.fromisoformat(day).isoformat() == day
    except ValueError:
        valid_date = False
    if (not valid_date or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):(?:00|30)", start_text)
            or f"{day}T{start_text}" <= now.strftime("%Y-%m-%dT%H:%M")):
        return "請選擇尚未開始的日期與時段。"
    hours, minutes = map(int, start_text.split(":"))
    start = hours + minutes / 60
    end = start + duration
    window = state.get("availability", {}).get(f"{coach}/{day}")
    if action == "reschedule" and (booking.get("flexEnrollments") or any(
        not entry.get("cancelled") for entry in booking.get("registryFlex", [])
    )) and (
        day != booking["date"] or start != booking["start"]
    ):
        return "這堂彈性團班已有學員預約，請先由櫃檯確認學員安排。"
    if end > 24 or (window and (start_text < window[0] or clock(end) > window[1])):
        return "所選時段超出教練設定的可上課時間。"
    court = int(values["court"])
    if any(item is not booking and not item.get("cancelledAt")
           and item.get("kind") != "暫停自助預約"
           and (item.get("court") == court or item.get("coach") == coach)
           and item.get("date") == day and item["start"] < end and start < item["end"] for item in items):
        return "這個場地或教練已有排程，請選其他時段。"
    if action == "create":
        booking = dict(id=identifier, kind=kind, coach=coach, students=[], registryStudents=students)
        if kind == "彈性團班":
            booking.update(capacity=4, flexEnrollments=[])
        items.append(booking)
    booking.update(date=day, start=start, end=end, court=court)
    return None


def create_lesson_series(state, coach, values, now):
    repeat = values.get("repeat", "1")
    if repeat == "1":
        return update_coach_schedule(state, coach, values, now)

    try:
        start_text = values.get("date", "")
        start = date.fromisoformat(start_text)
        if start.isoformat() != start_text:
            raise ValueError
        root = UUID(values.get("id", ""))
        if repeat == "4":
            dates = [(start + timedelta(weeks=week)).isoformat() for week in range(4)]
        elif repeat == "custom":
            dates = [start_text, *values.get("extra_dates", [])]
            if len(dates) < 2 or len(set(dates)) != len(dates):
                return "請選至少兩個不同的日期。"
            if any(date.fromisoformat(day).isoformat() != day for day in dates):
                raise ValueError
        else:
            return "請選擇有效的排課方式。"
    except (ValueError, OverflowError):
        return "請確認所有排課日期。"

    staged = dict(state, items=list(state["items"]))
    for index, day in enumerate(dates):
        # Keep the old weekly IDs so re-submitting an earlier batch cannot create a duplicate.
        key = str(index) if repeat == "4" else day
        booking_id = str(root if index == 0 else uuid5(root, key))
        error = update_coach_schedule(staged, coach, dict(values, date=day, id=booking_id), now)
        if error:
            return f"{day}：{error}本次課程尚未新增。"
    state["items"] = staged["items"]
    return None


def resolve_students(db, phones):
    numbers = [number.strip() for number in re.split(r"[,，\s]+", phones.strip()) if number.strip()]
    if not numbers:
        return []
    if len(numbers) > 20 or len(set(numbers)) != len(numbers):
        return None
    students = []
    for number in numbers:
        rows = db.execute("""
            select source_id, record ->> 'name' from unigo_members.imported_members
            where phone_raw=%s and coalesce(record ->> 'name', '') <> ''
            limit 2
        """, (number,)).fetchall()
        if len(rows) != 1:
            return None
        students.append({"sourceId": rows[0][0], "name": rows[0][1]})
    return students


def resolve_selected_students(db, ids):
    if len(ids) > 20 or len(set(ids)) != len(ids) or any(not 0 < len(value) <= 120 for value in ids):
        return None
    if not ids:
        return []
    rows = db.execute("""
        select source_id, record ->> 'name' from unigo_members.imported_members
        where source_id=any(%s) and coalesce(record ->> 'name', '') <> ''
    """, (ids,)).fetchall()
    names = dict(rows)
    if len(names) != len(ids):
        return None
    return [{"sourceId": source_id, "name": names[source_id]} for source_id in ids]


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
</style><main{% if embedded %} style="width:100%;margin:0"{% endif %}>{{ body }}</main></html>"""

COACH = """
<h1>{{ name }}</h1>
{% if not embedded %}<p><button id="coach-logout" type="button">登出</button>{% if desk %} · <a href="/">返回櫃檯</a>{% endif %} <span id="coach-logout-status" role="status"></span></p>
<script>
document.querySelector('#coach-logout').addEventListener('click', async () => {
  try {
    const response = await fetch('/desk/session', {method:'DELETE'});
    if (response.ok) { location.replace('/desk/lookup'); return; }
  } catch {}
  document.querySelector('#coach-logout-status').textContent='登出未完成，請再試一次。';
});
</script>{% endif %}
{% if desk %}<nav class="coach-picker" aria-label="選擇教練">
{% for coach_name in coaches %}<a href="{{ schedule_path }}?coach={{ loop.index0 }}"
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
<section class="panel"><h2>新增課程</h2>
<form method="post" id="create-lesson"><input type="hidden" name="action" value="create"><input type="hidden" name="id" value="{{ new_id }}">
<label>課程<select name="kind">{% for kind in kinds %}<option{% if draft.kind == kind %} selected{% endif %}>{{ kind }}</option>{% endfor %}</select></label>
<label>場地<select name="court">{% for court in courts %}<option value="{{ loop.index0 }}"{% if draft.court == loop.index0|string %} selected{% endif %}>{{ court }}</option>{% endfor %}</select></label>
<label>排課<select name="repeat">
<option value="1">單堂</option>
<option value="custom"{% if draft.repeat == 'custom' %} selected{% endif %}>自選多個日期</option>
<option value="4"{% if draft.repeat == '4' %} selected{% endif %}>每週同時段，共 4 堂</option>
</select></label>
<label>日期<input type="date" name="date" min="{{ today }}" value="{{ draft.date | default('') }}" required></label>
<fieldset class="wide" id="lesson-extra-dates" hidden disabled>
<legend>其他上課日期</legend>
<div id="lesson-date-list"></div>
<button type="button" id="lesson-add-date">加入日期</button>
</fieldset>
<label>開始<input type="time" name="start" step="1800" value="{{ draft.start | default('') }}" required></label>
<label>課程長度<select name="duration"><option value="1">1 小時</option><option value="2"{% if draft.duration == '2' %} selected{% endif %}>2 小時</option></select></label>
<fieldset class="wide" id="lesson-student-picker">
<legend>學員</legend>
<label>搜尋姓名或暱稱<input type="search" id="lesson-student-query" maxlength="60" autocomplete="off"></label>
<label>搜尋結果<select id="lesson-student-results" disabled><option value="">請先輸入姓名</option></select></label>
<div id="lesson-selected-students" aria-label="已選學員"></div>
<p id="lesson-student-status" role="status"></p>
</fieldset>
<p>一對一選 1 位、一對二選 2 位、團體課至少 1 位。彈性團班可先開課。</p>
<button class="primary">新增課程</button></form></section>
<script>
(() => {
  const form = document.querySelector('#create-lesson');
  const extraDates = document.querySelector('#lesson-extra-dates');
  const dateList = document.querySelector('#lesson-date-list');
  const addDateButton = document.querySelector('#lesson-add-date');
  function addDate(value = '') {
    const row = document.createElement('div');
    const label = document.createElement('label');
    label.textContent = '上課日期';
    const input = document.createElement('input');
    input.type = 'date';
    input.name = 'extra_date';
    input.min = form.elements.date.min;
    input.value = value;
    input.required = true;
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.textContent = '移除日期';
    remove.addEventListener('click', () => {
      row.remove();
      if (!dateList.children.length) addDate();
      addDateButton.focus();
    });
    label.append(input);
    row.append(label, remove);
    dateList.append(row);
    return input;
  }
  function updateDateMode() {
    extraDates.hidden = form.elements.repeat.value !== 'custom';
    extraDates.disabled = extraDates.hidden;
    if (!extraDates.hidden && !dateList.children.length) addDate();
  }
  for (const value of {{ draft.extra_dates | default([]) | tojson }}) addDate(value);
  addDateButton.addEventListener('click', () => addDate().focus());
  form.elements.repeat.addEventListener('change', updateDateMode);
  updateDateMode();
  const query = document.querySelector('#lesson-student-query');
  const results = document.querySelector('#lesson-student-results');
  const list = document.querySelector('#lesson-selected-students');
  const status = document.querySelector('#lesson-student-status');
  const selected = new Map();
  let matches = [];
  let requestNumber = 0;
  let searchController;
  let timer;
  function renderSelected() {
    list.replaceChildren();
    for (const person of selected.values()) {
      const row = document.createElement('p');
      const input = document.createElement('input');
      input.type = 'hidden';
      input.name = 'registry_student';
      input.value = person.id;
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.textContent = '移除';
      remove.setAttribute('aria-label', '移除 '+person.label);
      remove.addEventListener('click', () => {
        selected.delete(person.id);
        renderSelected();
        query.focus();
      });
      row.append(input, document.createTextNode(person.label+' '), remove);
      list.append(row);
    }
  }
  query.addEventListener('keydown', event => {
    if (event.key === 'Enter') event.preventDefault();
  });
  query.addEventListener('input', () => {
    clearTimeout(timer);
    searchController?.abort();
    const current = ++requestNumber;
    const text = query.value.trim();
    matches = [];
    results.replaceChildren(new Option(text ? '查詢中…' : '請先輸入姓名', ''));
    results.disabled = true;
    status.textContent = '';
    if (!text) return;
    timer = setTimeout(async () => {
      try {
        searchController = new AbortController();
        const response = await fetch('/staff/lesson-students', {
          method:'POST', signal:searchController.signal, headers:{'Content-Type':'application/json'}, body:JSON.stringify({query:text})
        });
        const data = await response.json();
        if (current !== requestNumber) return;
        if (!response.ok) {
          status.textContent = data.error;
          results.replaceChildren(new Option('無法查詢學員', ''));
          return;
        }
        matches = data;
        results.replaceChildren(new Option(matches.length ? '選擇學員' : '找不到學員', ''));
        for (const person of matches) results.add(new Option(person.label, person.id));
        results.disabled = !matches.length;
      } catch {
        if (current === requestNumber) {
          status.textContent = '暫時無法查詢學員。';
          results.replaceChildren(new Option('無法查詢學員', ''));
        }
      }
    }, 260);
  });
  results.addEventListener('change', () => {
    const person = matches.find(entry => entry.id === results.value);
    if (person) selected.set(person.id, person);
    results.value = '';
    renderSelected();
  });
  const kind = form.elements.kind;
  function updatePicker() {
    const picker = document.querySelector('#lesson-student-picker');
    picker.hidden = kind.value === '彈性團班';
    picker.disabled = picker.hidden;
  }
  kind.addEventListener('change', updatePicker);
  for (const student of {{ selected_students | tojson }}) {
    selected.set(student.sourceId, {id:student.sourceId, label:student.name});
  }
  renderSelected();
  updatePicker();
})();
</script>
<section class="panel coach-lessons"><h2>課表</h2>
{% for lesson in lessons %}
<article class="panel"><strong>{{ lesson.date }}　{{ lesson.kind }}</strong>
<p>{{ clock(lesson.start) }}–{{ clock(lesson.end) }}　{{ courts[lesson.court] if lesson.court in range(courts|length) else '' }}
{% if lesson.cancelledAt %}　已取消{% endif %}</p>
{% if lesson.registryStudents %}<p>學員：{{ lesson.registryStudents | map(attribute='name') | join('、') }}</p>{% endif %}
{% for student in lesson.registryStudents or [] %}
{% if lesson.registryCharges and student.sourceId in lesson.registryCharges %}
<p>{{ student.name }} · 已扣 1 堂</p>
{% elif lesson.id in tickets_by_lesson %}
{% set choices = tickets_by_lesson[lesson.id].get(student.sourceId, []) %}
{% if choices %}
<form method="post"><input type="hidden" name="action" value="charge">
<input type="hidden" name="id" value="{{ lesson.id }}"><input type="hidden" name="student" value="{{ student.sourceId }}">
<label>{{ student.name }} 的課券<select name="ticket" required>
<option value="">請選票券</option>{% for index, name in choices %}<option value="{{ index }}:{{ name }}">{{ name }}（第 {{ index + 1 }} 張）</option>{% endfor %}
</select></label><button>確認出席並扣 1 堂</button></form>
{% else %}<p>{{ student.name }} · 無可扣堂的課券</p>{% endif %}
{% endif %}{% endfor %}
{% if not lesson.cancelledAt and not lesson.charged and lesson.date ~ 'T' ~ clock(lesson.start) > now %}
<form method="post"><input type="hidden" name="action" value="reschedule">
<input type="hidden" name="id" value="{{ lesson.id }}">
<label>日期<input type="date" name="date" min="{{ today }}" value="{{ lesson.date }}" required></label>
<label>開始<input type="time" name="start" step="1800" value="{{ clock(lesson.start) }}" required></label>
<label>場地<select name="court">{% for court in courts %}<option value="{{ loop.index0 }}"
{% if lesson.court == loop.index0 %}selected{% endif %}>{{ court }}</option>{% endfor %}</select></label>
<button>儲存改期</button></form>{% endif %}</article>
{% else %}<p>目前沒有課程。</p>{% endfor %}
{% if pages > 1 %}<nav class="coach-picker" aria-label="課表分頁">
{% if previous_page %}<a href="{{ previous_page }}">上一頁</a>{% endif %}
<span>第 {{ page }}／{{ pages }} 頁</span>
{% if next_page %}<a href="{{ next_page }}">下一頁</a>{% endif %}
</nav>{% endif %}
</section>"""


def register_staff_workspace(app, cookie, desk_search, coach_access, charge_actor):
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
        return redirect("/" if can_open_desk else "/coach")

    @app.post("/staff/lesson-students")
    def lesson_students():
        token = request.cookies.get(cookie)
        desk_status, _ = desk_search(token, "")
        if desk_status != 200:
            status, coach = coach_access(token)
            if coach is None:
                return {"error": "請先登入有排課權限的工作台。"}, 503 if max(desk_status, status) >= 500 else 403
        body = request.get_json(silent=True)
        query = body.get("query") if isinstance(body, dict) else None
        if not isinstance(query, str) or not 0 < len(query.strip()) <= 60:
            return {"error": "請輸入姓名或暱稱。"}, 400
        url = os.environ.get("DATABASE_URL")
        if not url:
            return {"error": "暫時無法查詢學員。"}, 503
        query = query.strip().lower()
        try:
            with booking_store(None, url) as (db, _, _, _):
                rows = db.execute("""
                    select source_id, record ->> 'name', record ->> 'nickname', right(phone_raw, 4)
                    from unigo_members.imported_members
                    where coalesce(record ->> 'name', '') <> ''
                      and (strpos(lower(record ->> 'name'), %s) > 0
                           or strpos(lower(record ->> 'nickname'), %s) > 0)
                    order by (lower(record ->> 'name')=%s) desc, record ->> 'name', source_id
                    limit 15
                """, (query, query, query)).fetchall()
        except DatabaseError:
            return {"error": "暫時無法查詢學員。"}, 503
        return [
            {"id": source_id, "label": " · ".join(filter(None, (
                name, nickname if nickname != name else "", f"手機末四碼 {suffix}" if suffix else "",
            )))}
            for source_id, name, nickname, suffix in rows
        ]

    @app.route("/desk/student-scheduling", methods=["GET", "POST"])
    @app.route("/coach", methods=["GET", "POST"])
    def coach_workspace():
        embedded = request.path == "/desk/student-scheduling"
        token = request.cookies.get(cookie)
        desk_status, _ = desk_search(token, "")
        can_open_desk = desk_status == 200
        if embedded and not can_open_desk:
            return ("暫時無法確認櫃檯權限。", 503) if desk_status >= 500 else ("請重新登入櫃檯。", 403)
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
        page_text = request.args.get("page", "1")
        page = max(1, int(page_text)) if page_text.isascii() and page_text.isdigit() and len(page_text) <= 7 else 1
        charge_coach = coach_access(token)[1] if can_open_desk else coach
        can_charge = charge_coach is not None
        tickets_by_lesson = {}
        selected_students = []
        draft = {}
        notice = "已儲存。" if request.args.get("saved") == "1" else ""
        error = None
        values = request.form.to_dict() if write else {}
        actor = charge_actor(token) if can_charge and values.get("action") == "charge" else None
        try:
            with booking_store(None, url, write=write) as (db, table, placeholder, lock):
                row = db.execute(f"select version,data from {table} where id=1{lock}").fetchone()
                if not row:
                    return "暫時無法讀取課表。", 503
                version, data = row
                state = json.loads(data)
                if write:
                    previous = (booking_snapshots(state["items"])
                                if values.get("action") in ("create", "reschedule", "court") else None)
                    if values.get("action") == "create":
                        values["extra_dates"] = request.form.getlist("extra_date")
                        draft = values
                        if "phones" in values and not request.form.getlist("registry_student"):
                            students = resolve_students(db, values["phones"])
                        else:
                            students = resolve_selected_students(db, request.form.getlist("registry_student"))
                        if students is None:
                            error = "學員選擇已變更，請重新搜尋並選擇。"
                        else:
                            selected_students = students
                            values["registry_students"] = students
                    if not error and values.get("action") == "charge":
                        index, _, name = values.get("ticket", "").partition(":")
                        if not can_charge:
                            return "只有教練或兼任身分可在課表扣堂。", 403
                        if not actor or not index.isascii() or not index.isdigit() or len(index) > 6:
                            error = "請確認登入及課券選擇。"
                        else:
                            _, error = charge_registry_lesson(
                                db, state, values.get("id"), values.get("student"),
                                int(index), name, actor, now, coach=coach,
                            )
                    elif not error and values.get("action") == "create":
                        error = create_lesson_series(state, coach, values, now)
                    elif not error:
                        error = update_coach_schedule(state, coach, values, now)
                    if not error:
                        if previous is not None:
                            append_booking_history(state, previous)
                        db.execute(f"update {table} set version={placeholder}, data={placeholder} where id=1",
                                   (version + 1, json.dumps(state, ensure_ascii=False)))
                if not write or error:
                    lessons = sorted(
                        (item for item in state["items"] if item.get("coach") == coach and item.get("kind") in LESSONS),
                        key=lambda item: (item["date"], item["start"]), reverse=True,
                    )
                    pages = max(1, (len(lessons) + 19) // 20)
                    page = min(page, pages)
                    lessons = lessons[(page - 1) * 20:page * 20]
                if can_charge and (not write or error):
                    finished = [
                        lesson for lesson in lessons
                        if lesson.get("registryStudents") and not lesson.get("cancelledAt")
                        and datetime.combine(date.fromisoformat(lesson["date"]), time.min, TAIPEI)
                        + timedelta(hours=lesson["end"]) <= now
                    ]
                    ids = {student["sourceId"] for lesson in finished for student in lesson["registryStudents"]}
                    if ids:
                        records = dict(db.execute("""
                            select source_id, record from unigo_members.imported_members where source_id=any(%s)
                        """, (list(ids),)).fetchall())
                        tickets_by_lesson = {
                            lesson["id"]: {
                                student["sourceId"]: lesson_ticket_choices(records.get(student["sourceId"], {}), lesson)
                                for student in lesson["registryStudents"]
                            } for lesson in finished
                        }
        except DatabaseError:
            return "暫時無法存取課表。", 503
        params = {"coach": coach} if can_open_desk else {}
        if write and not error:
            saved_page = 1 if values.get("action") == "create" else page
            return redirect(f"{request.path}?{urlencode(dict(params, page=saved_page, saved=1))}", code=303)
        previous_page = f"{request.path}?{urlencode(dict(params, page=page-1))}" if page > 1 else None
        next_page = f"{request.path}?{urlencode(dict(params, page=page+1))}" if page < pages else None
        availability = sorted((key.split("/", 1)[1], window)
                              for key, window in state.get("availability", {}).items()
                              if key.startswith(f"{coach}/") and key.split("/", 1)[1] >= now.date().isoformat())
        body = render_template_string(COACH, name=COACHES[coach], notice=error or notice, clock=clock,
                                      today=now.date().isoformat(), now=now.strftime("%Y-%m-%dT%H:%M"),
                                      courts=COURTS, lessons=lessons, availability=availability, page=page, pages=pages,
                                      previous_page=previous_page, next_page=next_page,
                                      desk=can_open_desk, coach=coach, coaches=COACHES,
                                      embedded=embedded, schedule_path=request.path, tickets_by_lesson=tickets_by_lesson, selected_students=selected_students,
                                      kinds=("一對一", "一對二", "團體課", "彈性團班"), new_id=uuid4(), draft=draft)
        return render_template_string(PAGE, title="教練課表", body=Markup(body), embedded=embedded), (
            400 if error else 200
        )
