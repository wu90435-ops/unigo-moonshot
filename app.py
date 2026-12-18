import json
import os
from email.message import Message
from html import escape
from types import SimpleNamespace

from flask import Flask, Response, request
from psycopg import Error as DatabaseError

from server import Handler, ROOT, booking_store, seed

app = Flask(__name__, static_folder=None)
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


@app.get("/")
def home():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    notice = '<p style="margin:0;padding:8px;text-align:center;background:#f4f4f4">公開試用版 · 請使用示範身分，勿輸入正式會員資料或付款。 · <a href="/desk/lookup">櫃檯會員查詢</a></p>'
    lookup = '<div id="member-lookup-detail"></div>'
    migrated_lookup = (
        '<section class="panel" aria-label="舊會員查詢">'
        '<h2>舊會員資料</h2>'
        '<iframe title="查詢匯入的舊會員" loading="lazy" src="/desk/lookup" '
        'style="display:block;width:100%;height:480px;border:0"></iframe></section>'
    )
    html = html.replace(lookup, lookup + migrated_lookup, 1)
    return html.replace("</header>", "</header>" + notice, 1)


@app.get("/desk/lookup")
def desk_lookup():
    project = os.environ.get("SUPABASE_URL", "").rstrip("/")
    key = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "")
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    if not project.startswith("https://") or not key.startswith("sb_publishable_"):
        return Response("櫃檯登入尚未完成設定。", 503, headers=headers, mimetype="text/plain")
    page = (ROOT / "desk_lookup.html").read_text(encoding="utf-8")
    return Response(page.replace("__PROJECT__", escape(project)).replace("__KEY__", escape(key)),
                    headers=headers, mimetype="text/html")


@app.get("/app.js")
@app.get("/style.css")
def assets():
    return VercelBookingHandler(None).do_GET()


@app.route("/api/<path:operation>", methods=["GET", "POST"])
def api(operation):
    database_url = os.environ.get("DATABASE_URL")
    handler = VercelBookingHandler(database_url)
    if not database_url:
        return handler.reply(503, {"error": "試用資料庫尚未設定。"})
    try:
        if request.method == "GET" and operation == "state":
            with booking_store(None, database_url) as (db, table, placeholder, _):
                if db.execute(f"select id from {table} where id=1").fetchone() is None:
                    db.execute(f"insert into {table} values (1, 0, {placeholder}) on conflict do nothing",
                               (json.dumps(seed(), ensure_ascii=False),))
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
