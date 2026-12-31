"""LINE Login test entry point for the UNIGO member portal."""

import hmac
import json
import os
from hashlib import sha256
from html import escape
import re
from secrets import compare_digest, randbelow, token_bytes, token_urlsafe
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from flask import Blueprint, Response, g, redirect, request
from itsdangerous import BadData, TimestampSigner, URLSafeTimedSerializer
import psycopg
from psycopg import Error as DatabaseError

line_login = Blueprint("line_login", __name__)
CALLBACK = "https://unigo-moonshot.vercel.app/member/line/callback"
FLOW_COOKIE = "__Host-unigo-line-flow"
MEMBER_COOKIE = "__Host-unigo-line-member"
STAFF_FLOW_COOKIE = "__Host-unigo-staff-line-flow"
STAFF_RETURN_COOKIE = "__Host-unigo-staff-return"
STAFF_RETURN_PREFIX = "staff2"
FLOW_LIFETIME = 600
DESK_COOKIE = "__Host-unigo-desk"
STAFF_TOKEN_PREFIX = "line:"



def call_line(path, values):
    http_request = Request(
        "https://api.line.me" + path,
        data=urlencode(values).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urlopen(http_request, timeout=8) as response:
        return json.load(response)


def message(text, status=200, *, staff=False):
    title = "UNIGO 工作台登入" if staff else "UNIGO 會員 LINE 登入"
    container = '<main class="staff-signin">' if staff else "<main>"
    content = f'<section class="panel">{text}</section>' if staff else f"<p>{text}</p>"
    back = ('<p><a href="/desk/lookup">返回工作台登入</a></p>' if staff else
            '<p><a href="/member/line">返回 LINE 登入</a></p>')
    return Response(
        '<!doctype html><html lang="zh-Hant"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{title}</title><link rel="stylesheet" href="/style.css">'
        f'{container}<h1>UNIGO X MOONSHOT</h1>{content}' +
        back + '</main></html>',
        status=status, mimetype="text/html",
        headers={"Referrer-Policy": "no-referrer", "Cache-Control": "private, no-store"},
    )


def member_value(value):
    return escape(str(value)) if value is not None and value != "" else "未填"


def member_facts(fields):
    return "<dl>" + "".join(
        f"<div><dt>{label}</dt><dd>{member_value(value)}</dd></div>" for label, value in fields
    ) + "</dl>"


def record_list(rows, empty):
    if not rows:
        return f'<p class="member-empty">{empty}</p>'
    return "<ul>" + "".join(f"<li>{row}</li>" for row in rows) + "</ul>"


def court_display_text(value):
    return re.sub(r"1F-([12])(?![0-9])", lambda m: ("開放打位A", "開放打位B")[int(m[1])-1],
                  re.sub(r"開放打位 +([AB])", r"開放打位\1", str(value or "")))


def member_portal(member, bookings, orders, logout):
    courts = ("開放打位A", "開放打位B", "VIP", "2F-1", "2F-2")
    charges = member.get("lesson_charges") or []
    charged_ids = {entry.get("lesson_id") for entry in charges}
    booking_rows = []
    for item in bookings:
        if item.get("historicalStatus"):
            title = f'{member_value(item.get("date"))} · {member_value(court_display_text(item.get("kind")))}'
            clock = str(item.get("createdAt") or "")[11:16]
            status = member_value(item["historicalStatus"])
            booking_rows.append(f'<strong>{title}</strong><p>{member_value(clock)} · {status} · 歷史紀錄</p>')
            continue
        court = item.get("court")
        court_name = courts[court] if isinstance(court, int) and 0 <= court < len(courts) else court_display_text(court)
        title = f'{member_value(item.get("date"))} · {member_value(court_display_text(item.get("kind")))}'
        time_range = f'{member_value(item.get("start"))}–{member_value(item.get("end"))}'
        status = "已取消" if item.get("cancelledAt") or item.get("memberCancelledFlex") else "已預約"
        if item.get("id") in charged_ids:
            status += " · 已扣 1 堂"
        booking_rows.append(f'<strong>{title}</strong><p>{time_range} · {member_value(court_name)} · {status}</p>')

    order_rows = []
    for order in orders:
        date = str(order.get("createdAt") or "")[:10]
        total = order.get("receivedAmount", order.get("total"))
        amount = f"NT$ {total:,.0f}" if isinstance(total, (int, float)) else member_value(total)
        if order.get("historicalStatus"):
            detail = member_value(court_display_text(order.get("historicalDetail")))
            status = member_value(order["historicalStatus"])
            order_rows.append(f'<strong>{member_value(date)} · {amount}</strong><p>{detail} · {status} · 歷史紀錄</p>')
        else:
            status = "已收款" if order.get("confirmedAt") else "待確認匯款"
            order_rows.append(f'<strong>{member_value(date)} · {amount}</strong><p>{status}</p>')

    usage_rows = [
        f'<strong>{member_value(entry.get("lesson_date"))} · 扣 1 堂</strong>'
        f'<p>{member_value(entry.get("kind"))} · {member_value(entry.get("ticket"))}'
        f' · 扣後剩餘 {member_value(entry.get("remaining"))} 堂</p>'
        for entry in reversed(charges)
    ]
    ticket_rows = [
        f'<strong>{member_value(ticket.get("ticket"))}</strong>' + member_facts((
            ("發券日", ticket.get("issued_at")), ("剩餘次數", ticket.get("remaining")), ("到期日", ticket.get("expiry")),
        )) for ticket in member.get("tickets") or []
    ]
    sections = (
        ("預約紀錄", record_list(booking_rows, "目前沒有預約紀錄。")),
        ("結帳紀錄", record_list(order_rows, "目前沒有結帳紀錄。") +
         ('<h3>票券使用紀錄</h3>' + record_list(usage_rows, "") if usage_rows else "")),
        ("我的票券", record_list(ticket_rows, "目前沒有票券。")),
        ("個人資訊", member_facts((
            ("姓名", member.get("name")), ("暱稱", member.get("nickname")),
            ("信箱", member.get("email")), ("手機", member.get("phone")),
            ("生日", member.get("birthday")),
        ))),
    )
    cards = "".join(
        f'<details class="member-card" name="member-sections"><summary>{title}</summary>'
        f'<div class="member-card-content">{body}</div></details>'
        for title, body in sections
    )
    return Response(
        '<!doctype html><html lang="zh-Hant"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>會員中心｜UNIGO X MOONSHOT</title><link rel="stylesheet" href="/style.css">'
        '<style>'
        '.member-portal{max-width:900px;margin:24px auto;padding-bottom:16px}'
        '.member-header{display:flex;justify-content:space-between;align-items:center;gap:16px;'
        'padding:22px;background:#233b2d;color:#fff;border-radius:18px;margin-bottom:16px}'
        '.member-header h1{margin:4px 0 0;font-size:clamp(24px,5vw,34px)}'
        '.member-header form{display:block;margin:0}'
        '.member-header button{background:#fff;color:#233b2d;white-space:nowrap}'
        '.member-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;align-items:start}'
        '.member-card{min-width:0;background:#fff;border:1px solid #dce3d8;'
        'border-radius:16px;overflow-wrap:anywhere}'
        '.member-card summary{padding:18px 20px;font-size:18px;font-weight:700;color:#233b2d;cursor:pointer}'
        '.member-card summary:focus-visible,.member-booking:focus-visible{outline:2px solid #233b2d;outline-offset:3px}'
        '.member-card-content{padding:0 20px 16px;max-height:min(55vh,440px);overflow:auto}'
        '.member-booking{display:flex;align-items:center;justify-content:space-between;gap:12px;'
        'padding:15px 20px;margin-bottom:16px;background:#e7efdf;color:#233b2d;'
        'border-radius:14px;font-weight:700;text-decoration:none}'
        '.member-booking span{font-size:14px;font-weight:500}'
        '.member-card ul{padding:0;margin:0;list-style:none}'
        '.member-card li{padding:10px 0}.member-card li+li{border-top:1px solid #dce3d8}'
        '.member-card p{margin:4px 0;color:#536250}.member-card dl{margin:6px 0 0}'
        '.member-card dl div{display:grid;grid-template-columns:6em minmax(0,1fr);gap:8px;padding:3px 0}'
        '.member-card dt{color:#536250}.member-card dd{margin:0;font-weight:600}'
        '@media(max-width:640px){.member-grid{grid-template-columns:1fr}}'
        '</style><main class="member-portal"><div class="member-header"><div>'
        '<span>UNIGO X MOONSHOT</span><h1>會員中心</h1></div>' + logout +
        '</div><a class="member-booking" href="/member/shop">購買課程與會員方案</a>'
        '<a class="member-booking" href="/member/shop?view=booking">'
        '預約服務<span>彈性團班與球位</span></a>'
        '<div class="member-grid">' + cards + '</div></main></html>',
        mimetype="text/html",
        headers={"Referrer-Policy": "no-referrer", "Cache-Control": "private, no-store"},
    )


def member_history(db, source_id, member):
    bookings, orders = [], []
    records = db.execute("""
        select collection.kind, entry.value
        from unigo_demo.state s
        cross join (values ('items'), ('checkoutOrders')) as collection(kind)
        cross join lateral jsonb_array_elements(coalesce(
            nullif(s.data::jsonb -> collection.kind, 'null'::jsonb), '[]'::jsonb
        )) with ordinality as entry(value, position)
        where s.id=1 and (entry.value ->> 'registryMember' = %s or
            (collection.kind='items' and exists (
                select 1 from jsonb_array_elements(coalesce(entry.value -> 'registryStudents', '[]'::jsonb)) student
                where student ->> 'sourceId' = %s
            )) or (collection.kind='items' and exists (
                select 1 from jsonb_array_elements(coalesce(entry.value -> 'registryFlex', '[]'::jsonb)) enrollment
                where enrollment ->> 'source' = %s
            )))
        order by collection.kind, entry.position desc
    """, (source_id, source_id, source_id))
    for kind, record in records:
        if kind == "items":
            own = [entry for entry in record.get("registryFlex", []) if entry["source"] == source_id]
            if own and own[-1].get("cancelled"):
                record["memberCancelledFlex"] = True
            bookings.append(record)
        else:
            orders.append(record)
    bookings.extend(member.get("legacy_booking_history") or [])
    orders.extend(member.get("legacy_checkout_history") or [])
    bookings.sort(key=lambda item: (item.get("date",""), item.get("start",0)), reverse=True)
    orders.sort(key=lambda item: item.get("createdAt",""), reverse=True)
    return bookings, orders


@line_login.get("/member/line")
def member_line():
    token = request.cookies.get(MEMBER_COOKIE)
    if not token:
        return message('會員中心。<a href="/member/line/start">使用 LINE 登入</a>')
    try:
        with member_database() as db:
            row = db.execute("""
                select m.record, s.binding_code, s.binding_expires_at > now(), m.source_id
                from unigo_members.line_sessions s
                left join unigo_members.line_bindings b using (channel_id, line_subject)
                left join unigo_members.imported_members m using (source_id)
                where s.session_token=%s and s.expires_at > now()
            """, (token,)).fetchone()
            if row and row[0]:
                bookings, orders = member_history(db, row[3], row[0])
    except DatabaseError:
        return message("暫時無法讀取會員資料。", 503)
    if not row:
        return redirect("/member/line/start")
    member, code, code_valid, _ = row
    logout = '<form method="post" action="/member/line/logout"><button>登出</button></form>'
    if not member:
        if code and code_valid:
            return message("請將下方的一次性綁定碼 <strong>" + escape(code) +
                           '</strong> 交給櫃檯核對。有效期限 10 分鐘。 '
                           '<a href="/member/line">重新整理查看綁定結果</a>' + logout)
        return message('綁定碼已過期。<a href="/member/line/start">重新登入取得新碼</a>' + logout)
    return member_portal(member, bookings, orders, logout)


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


def staff_token_hash(token):
    return sha256(token.encode("utf-8")).hexdigest()


def staff_line_permissions(token):
    cached = g.get("staff_line_permission")
    if cached and cached[0] == token:
        return cached[1]
    try:
        with member_database() as db:
            row = db.execute("""
                select a.desk, a.coach_id, a.channel_id, a.line_subject
                from unigo_members.staff_line_sessions s
                join unigo_members.staff_line_access a using (channel_id, line_subject)
                where s.token_hash=%s and s.expires_at>now()
            """, (staff_token_hash(token),)).fetchone()
    except DatabaseError:
        return 503, None
    result = (200, row) if row else (401, None)
    g.staff_line_permission = (token, result)
    return result


def revoke_staff_line_session(token):
    with member_database() as db:
        db.execute("delete from unigo_members.staff_line_sessions where token_hash=%s",
                   (staff_token_hash(token),))


def new_staff_session(channel, subject):
    if not re.fullmatch(r"U[0-9a-fA-F]{32}", subject):
        raise ValueError("Invalid LINE user identifier")
    token = STAFF_TOKEN_PREFIX + token_urlsafe(32)
    with member_database() as db:
        db.execute("delete from unigo_members.staff_line_sessions where expires_at<=now()")
        created = db.execute("""
            insert into unigo_members.staff_line_sessions (token_hash, channel_id, line_subject, expires_at)
            select %s, channel_id, line_subject, now()+interval '8 hours'
            from unigo_members.staff_line_access
            where channel_id=%s and line_subject=%s
            returning token_hash
        """, (staff_token_hash(token), channel, subject)).fetchone()
    if not created:
        return message(
            '這個 LINE 帳號尚未開通後台權限。請向管理員出示以下資料。<br>'
            f'頻道 ID <code>{escape(channel)}</code><br>LINE 識別碼 <code>{escape(subject)}</code>',
            403, staff=True,
        )
    response = redirect("/staff")
    response.set_cookie(DESK_COOKIE, token, max_age=28800, secure=True, httponly=True, samesite="Lax", path="/")
    return response


@line_login.get("/staff/line/start")
def start_staff_line():
    return start_line_flow(STAFF_FLOW_COOKIE)


@line_login.get("/member/line/start")
def start():
    return start_line_flow(FLOW_COOKIE)


def staff_return_signer():
    return TimestampSigner(os.environ["LINE_CHANNEL_SECRET"], salt="unigo.staff.return.v1",
                           digest_method=sha256)


def valid_staff_return(state):
    if not re.fullmatch(STAFF_RETURN_PREFIX + r"[0-9a-f]{1,190}", state):
        return False
    try:
        signed = bytes.fromhex(state.removeprefix(STAFF_RETURN_PREFIX))
        staff_return_signer().unsign(signed, max_age=FLOW_LIFETIME)
    except (BadData, ValueError, KeyError):
        return False
    return True


def staff_return_nonce(state, pin):
    # A separate tab must reproduce the original OIDC nonce. Only LINE's single-use
    # code exchange and verified ID token can confirm the PIN, never state alone.
    key = os.environ["LINE_CHANNEL_SECRET"].encode()
    value = f"unigo.staff.return.nonce.v1:{state}:{pin}".encode("ascii")
    return hmac.new(key, value, sha256).hexdigest()


def start_line_flow(flow_cookie):
    channel = os.environ.get("LINE_CHANNEL_ID", "")
    if not channel.isdecimal() or not os.environ.get("LINE_CHANNEL_SECRET"):
        return message("LINE 登入尚未完成設定。", 503, staff=flow_cookie == STAFF_FLOW_COOKIE)
    if flow_cookie == STAFF_FLOW_COOKIE:
        qr = request.args.get("method") == "qr"
        if qr:
            state, nonce = "staff_" + token_urlsafe(32), token_urlsafe(32)
            instructions = ""
            label = "前往 LINE 顯示 QR Code"
        else:
            # Keep the state alphanumeric and separate from the private confirmation code.
            state = STAFF_RETURN_PREFIX + staff_return_signer().sign(token_bytes(16)).hex()
            pin = f"{randbelow(1_000_000):06d}"
            nonce = staff_return_nonce(state, pin)
            instructions = (
                '<h2>工作台登入</h2><p>請先記下這組確認碼，再開啟 LINE。</p>'
                f'<strong class="staff-pin">{pin}</strong>'
                '<p>返回後，若工作台要求確認，請輸入這組數字。有效時間為 10 分鐘。</p>'
            )
            label = "開啟 LINE 繼續登入"
        auth = line_authorization(channel, state, nonce, qr=qr)
        proof = staff_flow_signer().dumps([state, nonce])
        content = (f'{instructions}<a id="next" href="{escape(auth.location)}" data-proof="{escape(proof)}" '
                   f'data-state="{escape(state)}">{label}</a>')
        response = staff_flow_page(content, """
            const link = document.getElementById('next');
            const flow = JSON.stringify({state: link.dataset.state, proof: link.dataset.proof});
            for (const storage of ['sessionStorage', 'localStorage']) {
                try { window[storage].setItem('unigo.staff.flow', flow); }
                catch (_) { /* Storage may be disabled or isolated. */ }
            }
        """ + ("location.replace(link.href);" if qr else ""))
    else:
        state, nonce = token_urlsafe(32), token_urlsafe(32)
        response = line_authorization(channel, state, nonce)
    response.set_cookie(flow_cookie, f"{state}.{nonce}", max_age=FLOW_LIFETIME,
                        secure=True, httponly=True, samesite="Lax", path="/")
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def line_authorization(channel, state, nonce, qr=False):
    params = {
        "response_type": "code", "client_id": channel, "redirect_uri": CALLBACK,
        "state": state, "nonce": nonce, "scope": "openid profile",
    }
    if qr:
        params.update(disable_auto_login="true", initial_amr_display="lineqr", prompt="login")
    response = redirect("https://access.line.me/oauth2/v2.1/authorize?" + urlencode(params))
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@line_login.get("/staff/line/qr/continue")
def continue_staff_qr():
    state, _, nonce = request.cookies.get(STAFF_FLOW_COOKIE, "").partition(".")
    if not state or not nonce:
        return message("前往 LINE 前，瀏覽器未帶回工作台的登入 Cookie。", 400, staff=True)
    return line_authorization(os.environ.get("LINE_CHANNEL_ID", ""), state, nonce, qr=True)


def staff_flow_signer():
    return URLSafeTimedSerializer(os.environ["LINE_CHANNEL_SECRET"], salt="unigo.staff.browser-flow.v1")


def staff_flow_page(content, script):
    script_nonce = token_urlsafe(24)
    response = message(content, staff=True)
    response.set_data(response.get_data(as_text=True).replace(
        "</main>", f'<script nonce="{script_nonce}">{script}</script></main>'))
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        f"default-src 'none'; script-src 'nonce-{script_nonce}'; style-src 'self'; "
        "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
    return response


def resume_staff_flow(state, code):
    # The form action is fixed. Only the initiating origin can supply the browser proof.
    content = ('正在確認這台裝置的登入紀錄。'
               '<form id="resume" method="post" action="/staff/line/complete">'
               f'<input type="hidden" name="state" value="{escape(state)}">'
               f'<input type="hidden" name="code" value="{escape(code)}">'
               '<input type="hidden" name="proof"></form>')
    return staff_flow_page(content, """
        const form = document.getElementById('resume');
        for (const storage of ['sessionStorage', 'localStorage']) {
            try {
                const store = window[storage];
                const flow = JSON.parse(store.getItem('unigo.staff.flow'));
                if (flow && flow.state === form.elements.state.value) {
                    form.elements.proof.value = flow.proof;
                    store.removeItem('unigo.staff.flow');
                }
            } catch (_) { /* The same-origin form also retries the original cookie. */ }
        }
        history.replaceState(null, '', '/staff/line/complete');
        form.submit();
    """)


def staff_confirmation_form(state, code):
    content = (
        '<h2>確認工作台登入</h2>'
        '<p>請輸入開啟 LINE 前，這台裝置上顯示的 6 位數字。</p>'
        '<form method="post" action="/staff/line/confirm">'
        f'<input type="hidden" name="state" value="{escape(state)}">'
        f'<input type="hidden" name="code" value="{escape(code)}">'
        '<label>確認碼<input name="pin" type="text" inputmode="numeric" pattern="[0-9]{6}" '
        'maxlength="6" autocomplete="off" required></label>'
        '<button class="primary" type="submit">確認登入</button></form>'
        '<a href="/staff/line/start">忘記確認碼，重新登入</a>'
    )
    response = staff_flow_page(content, """
        const form = document.querySelector('form');
        form.addEventListener('submit', () => {
            form.querySelector('button').disabled = true;
        });
    """)
    # Check that this tab can retain the session cookie before spending the LINE code.
    response.set_cookie(STAFF_RETURN_COOKIE, staff_token_hash(state + "." + code),
                        max_age=FLOW_LIFETIME, secure=True, httponly=True, samesite="Lax", path="/")
    return response


@line_login.post("/staff/line/confirm")
def confirm_staff_return():
    if request.headers.get("Origin") != CALLBACK.split("/member/")[0]:
        return message("請從工作台重新登入。", 403, staff=True)
    state = request.form.get("state", "")
    code = request.form.get("code", "")
    pin = request.form.get("pin", "")
    if not valid_staff_return(state) or not code or not re.fullmatch(r"[0-9]{6}", pin):
        return message("登入資料不完整或已過期，請重新登入。", 400, staff=True)
    cookie = request.cookies.get(STAFF_RETURN_COOKIE, "")
    if not cookie:
        return message("這個分頁無法儲存登入 Cookie。請在 Safari 一般分頁允許 Cookie 後重新登入。",
                       400, staff=True)
    if not cookie.isascii() or not compare_digest(cookie, staff_token_hash(state + "." + code)):
        return message("請使用最近一次開啟的工作台登入分頁。", 400, staff=True)
    return finish_line_flow(code, staff_return_nonce(state, pin), True, STAFF_RETURN_COOKIE)


@line_login.post("/staff/line/complete")
def complete_staff_flow():
    if request.headers.get("Origin") != CALLBACK.split("/member/")[0]:
        return message("請從工作台重新登入。", 403, staff=True)
    state = request.form.get("state", "")
    code = request.form.get("code", "")
    can_confirm = valid_staff_return(state)
    if not code or not (can_confirm or re.fullmatch(r"staff_[A-Za-z0-9_-]{43}", state)):
        return message("登入資料不完整，請重新登入。", 400, staff=True)
    cookie_state, _, nonce = request.cookies.get(STAFF_FLOW_COOKIE, "").partition(".")
    if not nonce or not cookie_state.isascii() or not compare_digest(cookie_state, state):
        proof = request.form.get("proof", "")
        if not proof and can_confirm:
            return staff_confirmation_form(state, code)
        try:
            saved_state, nonce = staff_flow_signer().loads(proof, max_age=FLOW_LIFETIME)
        except (BadData, KeyError, ValueError, TypeError):
            return message('這次登入已失效。請<a href="/staff/line/start">重新取得工作台確認碼</a>。',
                           400, staff=True)
        if not compare_digest(saved_state, state):
            return message("登入資料與裝置紀錄不符，請重新登入。", 400, staff=True)
        # A different tab may already have started a newer login.
        return finish_line_flow(code, nonce, True, None)
    return finish_line_flow(code, nonce, True, STAFF_FLOW_COOKIE)


@line_login.get("/member/line/callback")
def callback():
    returned_state = request.args.get("state", "")
    direct = len(returned_state) > 43 and returned_state.startswith(STAFF_RETURN_PREFIX)
    if direct and not valid_staff_return(returned_state):
        return message("這次工作台登入已失效，請重新登入。", 400, staff=True)
    staff_state, _, staff_nonce = request.cookies.get(STAFF_FLOW_COOKIE, "").partition(".")
    staff = bool(staff_state and staff_nonce and staff_state.isascii() and returned_state.isascii()
                 and compare_digest(staff_state, returned_state))
    flow_cookie = STAFF_FLOW_COOKIE if staff else FLOW_COOKIE
    state, _, nonce = request.cookies.get(flow_cookie, "").partition(".")
    code = request.args.get("code", "")
    if (not state or not nonce or not returned_state.isascii()
            or not compare_digest(state, returned_state)):
        if direct or re.fullmatch(r"staff_[A-Za-z0-9_-]{43}", returned_state):
            if code and not request.args.get("error"):
                return resume_staff_flow(returned_state, code)
            return message("LINE 登入未完成，可以返回重試。", 400, staff=True)
        detail = ("登入返回時未收到此次登入的 Cookie。" if not state and not staff_state
                  else "登入返回資料與瀏覽器目前的登入紀錄不相符。")
        return message(detail + ' 工作人員請<a href="/desk/lookup">重新登入工作台</a>。', 400, staff=staff)
    if request.args.get("error"):
        code = ""
    return finish_line_flow(code, nonce, staff, flow_cookie)


def finish_line_flow(code, nonce, staff, flow_cookie):
    channel = os.environ.get("LINE_CHANNEL_ID", "")
    secret = os.environ.get("LINE_CHANNEL_SECRET")
    if not code:
        response = message("LINE 登入未完成，可以返回重試。", 400, staff=staff)
    elif not channel.isdecimal() or not secret:
        response = message("LINE 登入尚未完成設定。", 503, staff=staff)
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
            if staff:
                response = new_staff_session(channel, claims["sub"])
            else:
                response = new_member_session(channel, claims["sub"])
        except (OSError, ValueError, KeyError, TypeError, DatabaseError) as error:
            invalid_login = isinstance(error, ValueError) or (isinstance(error, HTTPError) and error.code == 400)
            if flow_cookie == STAFF_RETURN_COOKIE and invalid_login:
                response = message("確認碼不符或 LINE 授權已失效，請重新登入並使用新的確認碼。", 400, staff=True)
            else:
                response = message("暫時無法驗證 LINE 登入，請重新開始。", 502, staff=staff)
    if flow_cookie:
        response.delete_cookie(flow_cookie, secure=True, httponly=True, samesite="Lax", path="/")
    return response
