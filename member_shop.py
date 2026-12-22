"""Public ticket catalog and order submission for linked LINE members."""

from datetime import datetime
import json
import os
from uuid import UUID

from flask import Blueprint, Response, request, send_file
from psycopg import Error as DatabaseError

from line_login import MEMBER_COOKIE
from server import COURSE_LESSONS, COURSE_POINTS, PRICES, ROOT, TAIPEI, booking_store


shop = Blueprint("member_shop", __name__)
COURSE_TERMS = (
    (("private-", "pair-"), "private-lessons-v1"),
    (("adult-group",), "adult-group-v1"),
    (("flex-",), "flex-group-v1"),
)


@shop.get("/member/shop")
def catalog():
    return Response("""<!doctype html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>票卡｜UNIGO X MOONSHOT</title>
<link rel="stylesheet" href="/style.css">
<script src="/member/shop.js" defer></script>
</head>
<body class="member-view">
<header><div class="brand"><span class="mark">▥</span> UNIGO X MOONSHOT <small>預約球位</small></div></header>
<main><h1 id="title">票卡</h1>
<p id="shop-status" class="member-feedback" role="status"></p>
<section id="member-front"></section></main>
<nav id="member-nav" aria-label="會員選單">
<button type="button" data-shop-page="home"><span aria-hidden="true">⌂</span>主頁</button>
<button type="button" data-shop-page="tickets" aria-current="page"><span aria-hidden="true">▤</span>票卡</button>
<button type="button" data-shop-page="booking"><span aria-hidden="true">▦</span>預約</button>
<button type="button" data-shop-page="cart"><span aria-hidden="true">▱</span>購物車</button>
<button type="button" data-member-link><span aria-hidden="true">◎</span>會員中心</button>
</nav>
</body></html>""", mimetype="text/html")


@shop.get("/member/shop.js")
def catalog_script():
    return send_file(ROOT / "member_shop.js", mimetype="text/javascript")


@shop.post("/member/shop/orders")
def submit_order():
    # Require the site's JSON request and LINE session before touching orders.
    token = request.cookies.get(MEMBER_COOKIE)
    if not token:
        return {"error": "請先用 LINE 登入會員中心，再回到購物車。"}, 401
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return {"error": "無法讀取訂單。"}, 400
    try:
        order_id = str(UUID(body.get("id", "")))
    except (AttributeError, TypeError, ValueError):
        return {"error": "訂單編號有誤。"}, 400
    products = body.get("products")
    if (not isinstance(products, list) or not 1 <= len(products) <= len(COURSE_LESSONS) + len(COURSE_POINTS)
            or not all(isinstance(product, str) and (product in COURSE_LESSONS or product in COURSE_POINTS)
                       for product in products)
            or len(set(products)) != len(products)):
        return {"error": "請確認購物車中的課程。會員方案與儲值請至櫃檯辦理。"}, 400
    required = [version for prefixes, version in COURSE_TERMS
                if any(product.startswith(prefixes) for product in products)]
    accepted = body.get("terms")
    if not isinstance(accepted, list) or not all(version in accepted for version in required):
        return {"error": "請先閱讀並同意課程使用須知。"}, 400

    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        return {"error": "訂單服務暫時無法使用。"}, 503
    try:
        with booking_store(None, database_url, write=True) as (db, table, placeholder, lock):
            member = db.execute("""
                select member.source_id, member.record ->> 'name'
                from unigo_members.line_sessions session
                join unigo_members.line_bindings binding using (channel_id, line_subject)
                join unigo_members.imported_members member using (source_id)
                where session.session_token=%s and session.expires_at > now()
            """, (token,)).fetchone()
            if not member:
                return {"error": "請完成 LINE 登入與會員綁定後再送出訂單。"}, 403
            row = db.execute(f"select version, data from {table} where id=1{lock}").fetchone()
            if not row:
                return {"error": "訂單服務暫時無法使用。"}, 503
            version, data = row
            state = json.loads(data)
            orders = state.setdefault("checkoutOrders", [])
            existing = next((order for order in orders if order.get("id") == order_id), None)
            if existing:
                if existing.get("registryMember") != member[0] or existing.get("ids") != products:
                    return {"error": "訂單編號已使用，請重新整理購物車。"}, 409
                return {"id": order_id, "total": existing["total"]}
            now = datetime.now(TAIPEI).isoformat(timespec="seconds")
            total = sum(PRICES[product] for product in products)
            orders.append({
                "id": order_id, "ids": products, "registryMember": member[0], "memberName": member[1],
                "source": "member-shop", "total": total, "createdAt": now,
                "acceptedTermsVersions": required, "checkoutTermsAcceptedAt": now,
            })
            db.execute(f"update {table} set version={placeholder}, data={placeholder} where id=1",
                       (version + 1, json.dumps(state, ensure_ascii=False)))
    except DatabaseError:
        return {"error": "暫時無法確認訂單結果。可查看結帳紀錄，或保留目前購物車重試。"}, 503
    return {"id": order_id, "total": total}, 201
