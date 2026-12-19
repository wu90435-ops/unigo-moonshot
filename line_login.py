"""LINE Login test entry point for the UNIGO member portal."""

import json
import os
from html import escape
import re
from secrets import compare_digest, randbelow, token_urlsafe
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from flask import Blueprint, Response, redirect, request
import psycopg
from psycopg import Error as DatabaseError

line_login = Blueprint("line_login", __name__)
CALLBACK = "https://unigo-moonshot.vercel.app/member/line/callback"
FLOW_COOKIE = "__Host-unigo-line-flow"
MEMBER_COOKIE = "__Host-unigo-line-member"


def call_line(path, values):
    http_request = Request(
        "https://api.line.me" + path,
        data=urlencode(values).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urlopen(http_request, timeout=8) as response:
        return json.load(response)


def message(text, status=200):
    return Response(
        '<!doctype html><html lang="zh-Hant"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>UNIGO 會員 LINE 登入</title><link rel="stylesheet" href="/style.css">'
        '<main><h1>UNIGO X MOONSHOT</h1><p>' + text + '</p>'
        '<p><a href="/member/line">返回 LINE 登入</a></p></main></html>',
        status=status, mimetype="text/html",
        headers={"Referrer-Policy": "no-referrer"},
    )


@line_login.get("/member/line")
def member_line():
    token = request.cookies.get(MEMBER_COOKIE)
    if not token:
        return message('會員中心。<a href="/member/line/start">使用 LINE 登入</a>')
    try:
        with member_database() as db:
            row = db.execute("""
                select m.record, s.binding_code, s.binding_expires_at > now()
                from unigo_members.line_sessions s
                left join unigo_members.line_bindings b using (channel_id, line_subject)
                left join unigo_members.imported_members m using (source_id)
                where s.session_token=%s and s.expires_at > now()
            """, (token,)).fetchone()
    except DatabaseError:
        return message("暫時無法讀取會員資料。", 503)
    if not row:
        return redirect("/member/line/start")
    member, code, code_valid = row
    logout = '<form method="post" action="/member/line/logout"><button>登出</button></form>'
    if not member:
        if code and code_valid:
            return message("請將下方的一次性綁定碼 <strong>" + escape(code) +
                           '</strong> 交給櫃檯核對。有效期限 10 分鐘。 '
                           '<a href="/member/line">重新整理查看綁定結果</a>' + logout)
        return message('綁定碼已過期。<a href="/member/line/start">重新登入取得新碼</a>' + logout)
    rows = '<li>'.join(
        escape(str(entry["ticket"])) + ' · 剩餘 ' + escape(str(entry.get("remaining") or "未填")) +
        ' · 到期日 ' + escape(str(entry.get("expiry") or "未填"))
        for entry in member.get("tickets", [])
    )
    tickets = '<ul><li>' + rows.replace('<li>', '</li><li>') + '</li></ul>' if rows else '<p>目前沒有票券。</p>'
    return message(escape(member["name"]) + ' · 我的票券' + tickets + logout)


def member_database():
    return psycopg.connect(os.environ.get("DATABASE_URL", ""), connect_timeout=5,
                           prepare_threshold=None)


def new_member_session(channel, subject):
    token = token_urlsafe(32)
    with member_database() as db:
        db.execute("delete from unigo_members.line_sessions where expires_at <= now()")
        for _ in range(12):
            code = f"{randbelow(1_000_000):06d}"
            inserted = db.execute("""
                insert into unigo_members.line_sessions
                    (session_token, channel_id, line_subject, binding_code, binding_expires_at, expires_at)
                values (%s,%s,%s,%s,now()+interval '10 minutes',now()+interval '2 hours')
                on conflict (binding_code) do nothing returning session_token
            """, (token, channel, subject, code)).fetchone()
            if inserted:
                break
        else:
            return message("暫時無法產生綁定碼，請重新登入。", 503)
    response = redirect("/member/line")
    response.set_cookie(MEMBER_COOKIE, token, secure=True, httponly=True,
                        samesite="Lax", path="/", max_age=7200)
    return response


@line_login.post("/member/line/logout")
def member_logout():
    token = request.cookies.get(MEMBER_COOKIE)
    if token:
        try:
            with member_database() as db:
                db.execute("delete from unigo_members.line_sessions where session_token=%s", (token,))
        except DatabaseError:
            return message("登出暫時失敗，請稍後重試。", 503)
    response = redirect("/member/line")
    response.delete_cookie(MEMBER_COOKIE, secure=True, httponly=True, samesite="Lax", path="/")
    return response


def bind_member(source_id, code):
    if not re.fullmatch(r"(?:[0-9]{6}|[A-Za-z0-9_-]{12})", code):
        return {"error": "請輸入完整的綁定碼。"}, 400
    try:
        with member_database() as db:
            failures, = db.execute("""
                insert into unigo_members.line_binding_throttle as throttle
                    (singleton, window_start, failures)
                values (true, date_trunc('minute', now()), 0)
                on conflict (singleton) do update set
                    failures = case when throttle.window_start < excluded.window_start
                                    then 0 else throttle.failures end,
                    window_start = greatest(throttle.window_start, excluded.window_start)
                returning failures
            """).fetchone()
            if failures >= 5:
                return {"error": "綁定碼輸錯次數過多，請稍後再試。"}, 429
            pending = db.execute("""
                select channel_id,line_subject from unigo_members.line_sessions
                where binding_code=%s and binding_expires_at>now() and expires_at>now()
                for update
            """, (code,)).fetchone()
            if not pending:
                db.execute("""
                    update unigo_members.line_binding_throttle
                    set failures=failures+1 where singleton
                """)
                return {"error": "綁定碼已使用、過期或不存在。"}, 409
            member = db.execute("select 1 from unigo_members.imported_members where source_id=%s",
                                (source_id,)).fetchone()
            if not member:
                return {"error": "找不到這位會員。"}, 404
            binding = db.execute("""
                insert into unigo_members.line_bindings (channel_id,line_subject,source_id)
                values (%s,%s,%s) on conflict do nothing returning source_id
            """, (*pending, source_id)).fetchone()
            if not binding:
                return {"error": "此會員或 LINE 帳號已綁定。"}, 409
            db.execute("update unigo_members.line_sessions set binding_code=null where binding_code=%s", (code,))
        return {"linked": True}
    except DatabaseError:
        return {"error": "暫時無法綁定，請重新確認會員資料。"}, 503


@line_login.get("/member/line/start")
def start():
    channel = os.environ.get("LINE_CHANNEL_ID", "")
    if not channel.isdecimal() or not os.environ.get("LINE_CHANNEL_SECRET"):
        return message("LINE 登入尚未完成設定。", 503)
    state, nonce = token_urlsafe(32), token_urlsafe(32)
    url = "https://access.line.me/oauth2/v2.1/authorize?" + urlencode({
        "response_type": "code", "client_id": channel, "redirect_uri": CALLBACK,
        "state": state, "nonce": nonce, "scope": "openid profile",
    })
    response = redirect(url)
    response.set_cookie(FLOW_COOKIE, f"{state}.{nonce}", max_age=600,
                        secure=True, httponly=True, samesite="Lax", path="/")
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@line_login.get("/member/line/callback")
def callback():
    state, _, nonce = request.cookies.get(FLOW_COOKIE, "").partition(".")
    returned_state = request.args.get("state", "")
    code = request.args.get("code", "")
    channel = os.environ.get("LINE_CHANNEL_ID", "")
    secret = os.environ.get("LINE_CHANNEL_SECRET")
    if (not state or not nonce or not returned_state.isascii()
            or not compare_digest(state, returned_state)):
        response = message("登入連線已過期，請重新開始。", 400)
    elif request.args.get("error") or not code:
        response = message("LINE 登入未完成，可以返回重試。", 400)
    elif not channel.isdecimal() or not secret:
        response = message("LINE 登入尚未完成設定。", 503)
    else:
        try:
            authorization = call_line("/oauth2/v2.1/token", {
                "grant_type": "authorization_code", "code": code,
                "redirect_uri": CALLBACK, "client_id": channel, "client_secret": secret,
            })
            claims = call_line("/oauth2/v2.1/verify", {
                "id_token": authorization["id_token"], "client_id": channel, "nonce": nonce,
            })
            if claims.get("aud") != channel or claims.get("nonce") != nonce or not claims.get("sub"):
                raise ValueError("LINE identity verification failed")
            response = new_member_session(channel, claims["sub"])
        except (OSError, TimeoutError, ValueError, KeyError, TypeError, DatabaseError):
            response = message("暫時無法驗證 LINE 登入，請重新開始。", 502)
    response.delete_cookie(FLOW_COOKIE, secure=True, httponly=True, samesite="Lax", path="/")
    return response
