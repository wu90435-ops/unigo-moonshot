from base64 import urlsafe_b64decode
import json
import os
from copy import deepcopy
from datetime import date, datetime
from email.message import Message
from types import SimpleNamespace

from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from flask import Flask, Response, redirect, request
from psycopg import Error as DatabaseError

from server import Handler, ROOT, TAIPEI, append_booking_history, booking_snapshots, booking_store, seed
from member_booking import apply_member_booking, charge_registry_lesson, extend_ticket_expiry
from coach_workspace import COACHES, register_staff_workspace
from line_login import (
    DESK_COOKIE, STAFF_TOKEN_PREFIX, bind_member, line_login, member_database,
    revoke_staff_line_session, staff_line_permissions,
)

from registry_sales import collect
from member_shop import shop
from member_reservations import reservations

app = Flask(__name__, static_folder=None)
app.register_blueprint(shop)
app.register_blueprint(reservations)
app.register_blueprint(line_login)
app.config["MAX_CONTENT_LENGTH"] = 500000


class VercelBookingHandler(Handler):
    def __init__(self, database_url):
        self.server = SimpleNamespace(database=None, database_url=database_url)
        self.path = request.path
        self.rfile = request.stream
        self.headers = Message()
        self.headers["Content-Length"] = str(request.content_length or 0)
        self.headers["Content-Type"] = request.content_type or ""

    def response(self, status, body, content_type):
        return Response(body, status=status, content_type=content_type + "; charset=utf-8",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    def send_error(self, status):
        return self.reply(status, {"error": "查無功能。"})


def supabase_post(path, data, token=None):
    project = os.environ.get("SUPABASE_URL", "").rstrip("/")
    key = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "")
    if not project.startswith("https://") or not key.startswith("sb_publishable_"):
        return 503, None
    headers = {"Content-Type": "application/json", "apikey": key}
    if token:
        headers["Authorization"] = "Bearer " + token
    call = Request(project + path, data=json.dumps(data).encode(), headers=headers)
    try:
        with urlopen(call, timeout=5) as result:
            body = result.read()
            return result.status, json.loads(body) if body else None
    except HTTPError as error:
        return error.code, None
    except (URLError, TimeoutError, ValueError):
        return 503, None


def staff_line_only():
    return os.environ.get("STAFF_LINE_ONLY") == "1"


def desk_search(token, query):
    if not token:
        return 401, None
    if not token.startswith(STAFF_TOKEN_PREFIX):
        if staff_line_only():
            return 401, None
        return supabase_post("/rest/v1/rpc/unigo_desk_find_members", {"search_text": query}, token)
    status, permissions = staff_line_permissions(token)
    if status != 200:
        return status, None
    if not permissions[0]:
        return 403, None
    query = query.strip().lower()
    if not 2 <= len(query) <= 80:
        return 200, []
    try:
        with member_database() as db:
            rows = db.execute("""
                select record from unigo_members.imported_members
                where strpos(lower(phone_raw), %s)>0
                   or strpos(lower(record ->> 'name'), %s)>0
                   or strpos(lower(record ->> 'nickname'), %s)>0
                order by record ->> 'name', source_id limit 25
            """, (query, query, query)).fetchall()
    except DatabaseError:
        return 503, None
    return 200, [record for (record,) in rows]


def coach_access(token):
    if not token:
        return 401, None
    if token.startswith(STAFF_TOKEN_PREFIX):
        status, permissions = staff_line_permissions(token)
        coach = permissions[1] if permissions else None
    else:
        if staff_line_only():
            return 401, None
        status, coach = supabase_post("/rest/v1/rpc/unigo_current_coach", {}, token)
    return status, coach if status == 200 and type(coach) is int and 0 <= coach < len(COACHES) else None


def staff_charge_actor(token):
    if not token:
        return None
    if token.startswith(STAFF_TOKEN_PREFIX):
        status, permissions = staff_line_permissions(token)
        return f"line:{permissions[2]}:{permissions[3]}" if status == 200 else None
    # Called only after the staff RPC has accepted this Supabase access token.
    try:
        payload = token.split(".")[1]
        subject = json.loads(urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("sub")
        return f"supabase:{subject}" if subject else None
    except (ValueError, IndexError, AttributeError):
        return None


register_staff_workspace(app, DESK_COOKIE, desk_search, coach_access, staff_charge_actor)


@app.after_request
def prevent_staff_data_caching(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/")
def home():
    status, _ = desk_search(request.cookies.get(DESK_COOKIE), "")
    if status != 200:
        return redirect("/desk/lookup") if status < 500 else (
            "櫃檯登入服務暫時無法連線。", 503
        )
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    return html.replace('id="staff-member-lookup"',
                        'id="staff-member-lookup" data-desk-session="active"', 1).replace(
                            '會員姓名 <input', '會員 <input', 1).replace(
                            '輸入姓名或其中一部分', '輸入姓名、暱稱或手機', 1)


@app.get("/desk/lookup")
def desk_lookup():
    html = (ROOT / "desk_lookup.html").read_text(encoding="utf-8")
    if staff_line_only():
        start = html.index("<!-- EMAIL_LOGIN_START -->")
        end = html.index("<!-- EMAIL_LOGIN_END -->")
        html = html[:start] + html[end:]
    return Response(html, mimetype="text/html")


@app.post("/desk/session")
def desk_login():
    if staff_line_only():
        return {"error": "請使用 LINE 登入後台。"}, 403
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return {"error": "請輸入 Email 和密碼。"}, 400
    email, password = body.get("email"), body.get("password")
    if not all(isinstance(value, str) and 0 < len(value) <= 1024 for value in (email, password)):
        return {"error": "請輸入 Email 和密碼。"}, 400
    status, payload = supabase_post("/auth/v1/token?grant_type=password",
                                   {"email": email, "password": password})
    if status != 200 or not isinstance(payload, dict) or not payload.get("access_token"):
        return {"error": "登入暫時無法完成。" if status >= 500 else "登入失敗，請確認 Email 和密碼。"}, (
            503 if status >= 500 else 401
        )
    token = payload["access_token"]
    status, _ = desk_search(token, "")
    if status != 200:
        coach_status, coach = coach_access(token)
        if coach is None:
            unavailable = max(status, coach_status) >= 500
            return {"error": "暫時無法確認工作台權限。" if unavailable else "這個帳號沒有工作台權限。"}, (
                503 if unavailable else 403
            )
    response = Response(status=204)
    response.set_cookie(DESK_COOKIE, token, secure=True, httponly=True, samesite="Strict", path="/")
    return response


@app.delete("/desk/session")
def desk_logout():
    token = request.cookies.get(DESK_COOKIE, "")
    if token.startswith(STAFF_TOKEN_PREFIX):
        try:
            revoke_staff_line_session(token)
        except DatabaseError:
            return {"error": "暫時無法登出，請再試一次。"}, 503
    response = Response(status=204)
    response.delete_cookie(DESK_COOKIE, secure=True, httponly=True, samesite="Strict", path="/")
    return response


@app.post("/desk/members")
def desk_members():
    body = request.get_json(silent=True)
    query = body.get("query") if isinstance(body, dict) else None
    if not isinstance(query, str) or not 2 <= len(query.strip()) <= 80:
        return {"error": "請輸入 2 至 80 個字元。"}, 400
    status, rows = desk_search(request.cookies.get(DESK_COOKIE), query.strip())
    if status != 200 or not isinstance(rows, list):
        return {"error": "無法查詢會員資料。"}, 503 if status >= 500 else 401
    return rows


@app.post("/desk/line-binding")
def desk_line_binding():
    status, _ = desk_search(request.cookies.get(DESK_COOKIE), "")
    if status != 200:
        return {"error": "請先登入櫃檯。"}, 503 if status >= 500 else 401
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or any(not isinstance(body.get(key), str) for key in ("phone", "code")):
        return {"error": "請選擇會員並輸入綁定碼。"}, 400
    return bind_member("legacy:" + body["phone"], body["code"].strip())


@app.post("/desk/lesson-charge")
def desk_lesson_charge():
    token = request.cookies.get(DESK_COOKIE)
    status, _ = desk_search(token, "")
    if status != 200:
        return {"error": "請先登入櫃檯。"}, 503 if status >= 500 else 401
    body = request.get_json(silent=True)
    if (not isinstance(body, dict) or type(body.get("index")) is not int
            or any(not isinstance(body.get(key), str) for key in ("phone", "id", "name"))):
        return {"error": "請選擇課程與票券。"}, 400
    actor = staff_charge_actor(token)
    url = os.environ.get("DATABASE_URL")
    if not url or not actor:
        return {"error": "暫時無法確認櫃檯工作階段。"}, 503
    try:
        with booking_store(None, url, write=True) as (db, table, placeholder, lock):
            row = db.execute(f"select version,data from {table} where id=1{lock}").fetchone()
            if not row:
                return {"error": "暫時無法讀取課表。"}, 503
            version, data = row
            state = json.loads(data)
            status, error = charge_registry_lesson(db, state, body["id"], "legacy:" + body["phone"],
                                                   body["index"], body["name"], actor, datetime.now(TAIPEI))
            if error:
                return {"error": error}, status
            db.execute(f"update {table} set version={placeholder}, data={placeholder} where id=1",
                       (version + 1, json.dumps(state, ensure_ascii=False)))
        return {"charged": True}
    except DatabaseError:
        return {"error": "暫時無法確認是否已扣堂，請重新查詢。"}, 503


@app.post("/desk/ticket-expiry")
def desk_ticket_expiry():
    status, _ = desk_search(request.cookies.get(DESK_COOKIE), "")
    if status != 200:
        return {"error": "請先登入櫃檯。"}, 503 if status >= 500 else 401
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return {"error": "請選擇要展延的票券。"}, 400
    phone, index, expected = body.get("phone"), body.get("index"), body.get("ticket")
    new_date, reason = body.get("expiry"), body.get("reason", "")
    if (not isinstance(phone, str) or not 0 < len(phone) <= 80 or type(index) is not int
            or not isinstance(expected, dict) or not isinstance(new_date, str)
            or not isinstance(reason, str) or len(reason) > 120):
        return {"error": "請確認票券、到期日和展延備註。"}, 400
    try:
        expiry = date.fromisoformat(new_date)
        if expiry.isoformat() != new_date:
            raise ValueError
    except ValueError:
        return {"error": "請輸入有效的到期日。"}, 400

    source_id = "legacy:" + phone
    try:
        with member_database() as db:
            row = db.execute("""
                select record from unigo_members.imported_members where source_id=%s for update
            """, (source_id,)).fetchone()
            if not row:
                return {"error": "找不到這位會員。"}, 404
            member = row[0]
            status, error = extend_ticket_expiry(member, index, expected, expiry, reason.strip(), datetime.now(TAIPEI))
            if error:
                return {"error": error}, status
            db.execute("""
                update unigo_members.imported_members set record=%s::jsonb where source_id=%s
            """, (json.dumps(member, ensure_ascii=False), source_id))
        return {"ticket": member["tickets"][index]}
    except DatabaseError:
        app.logger.exception("UNIGO ticket expiry update failed")
        return {"error": "暫時無法確認是否已儲存，請重新查詢票券。"}, 503


@app.post("/desk/member-booking")
def desk_member_booking():
    status, _ = desk_search(request.cookies.get(DESK_COOKIE), "")
    if status != 200:
        return {"error": "請先登入櫃檯。"}, 503 if status >= 500 else 401
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("phone"), str):
        return {"error": "請先選擇會員。"}, 400
    url = os.environ.get("DATABASE_URL")
    if not url:
        return {"error": "尚未設定資料庫。"}, 503
    source_id = "legacy:" + body["phone"]
    try:
        with booking_store(None, url, write=True) as (db, table, placeholder, lock):
            version, data = db.execute(f"select version,data from {table} where id=1{lock}").fetchone()
            row = db.execute("select record from unigo_members.imported_members where source_id=%s for update",
                             (source_id,)).fetchone()
            if not row:
                return {"error": "找不到這位會員。"}, 404
            state, member = json.loads(data), row[0]
            before = deepcopy(booking_snapshots(state["items"]))
            status, error = apply_member_booking(state, member, source_id, body, datetime.now(TAIPEI))
            if error:
                return {"error": error}, status
            if booking_snapshots(state["items"]) != before:
                append_booking_history(state, before)
                db.execute("update unigo_members.imported_members set record=%s::jsonb where source_id=%s",
                           (json.dumps(member, ensure_ascii=False), source_id))
                version += 1
                db.execute(f"update {table} set version={placeholder}, data={placeholder} where id=1",
                           (version, json.dumps(state, ensure_ascii=False)))
        return {"state": state, "version": version, "member": member}
    except DatabaseError:
        app.logger.exception("UNIGO member booking database error")
        return {"error": "暫時無法確認預約結果，請查看會員預約紀錄。"}, 503


@app.get("/app.js")
@app.get("/style.css")
def assets():
    return VercelBookingHandler(None).do_GET()


@app.route("/api/<path:operation>", methods=["GET", "POST"])
def api(operation):
    status, _ = desk_search(request.cookies.get(DESK_COOKIE), "")
    if status != 200:
        return {"error": "櫃檯登入已失效或暫時無法驗證。"}, 503 if status >= 500 else 401
    if operation == "orders":
        return {"error": "會員自助服務尚未開放。"}, 403
    database_url = os.environ.get("DATABASE_URL")
    handler = VercelBookingHandler(database_url)
    if not database_url:
        return handler.reply(503, {"error": "試用資料庫尚未設定。"})
    try:
        if request.method == "POST" and operation == "orders/void":
            handler.staff_actor = staff_charge_actor(request.cookies.get(DESK_COOKIE))
            if not handler.staff_actor:
                return {"error": "請重新登入櫃檯。"}, 401
        if request.method == "POST" and operation in ("orders/renew", "orders/collect"):
            body = request.get_json(silent=True)
            if not isinstance(body, dict):
                return {"error": "訂單格式無效。"}, 400
            actor = staff_charge_actor(request.cookies.get(DESK_COOKIE)) or "櫃檯"
            return collect(database_url, body, operation == "orders/renew", actor)
        if request.method == "GET" and operation == "state":
            known = request.args.get("version", "")
            known_version = int(known) if known.isascii() and known.isdigit() and len(known) <= 18 else -1
            with booking_store(None, database_url) as (db, table, placeholder, _):
                query = f"select version, case when version={placeholder} then null else data end from {table} where id=1"
                row = db.execute(query, (known_version,)).fetchone()
                if row is None:
                    db.execute(f"insert into {table} values (1, 0, {placeholder}) on conflict do nothing",
                               (json.dumps(seed(), ensure_ascii=False),))
                    row = db.execute(query, (-1,)).fetchone()
            version, data = row
            if data is None and version == known_version:
                return Response(status=204)
            return {"version": version, "state": json.loads(data)}
        return handler.do_GET() if request.method == "GET" else handler.do_POST()
    except DatabaseError as error:
        detail = str(error).lower()
        reason = next((label for marker, label in (
            ("password authentication failed", "invalid_password"),
            ("tenant or user not found", "invalid_pooler_user"),
            ("timeout", "connection_timeout"),
            ("network is unreachable", "network_unreachable"),
            ("could not translate host name", "invalid_hostname"),
            ("invalid connection option", "invalid_connection_string"),
            ("invalid percent", "invalid_connection_string"),
        ) if marker in detail), "database_error")
        app.logger.error("UNIGO database: %s (SQLSTATE %s)", reason, error.sqlstate or "unavailable")
        return handler.reply(503, {"error": "試用資料庫無法連線或尚未初始化。"})
