"""Collect a registered member's payment and issue individual entitlements atomically."""
from datetime import datetime, timedelta
from uuid import UUID
import json

from server import (COURSE_LESSONS, COURSE_POINTS, FLEX_DAYS, PRICES, RENTAL_MEMBERSHIPS,
                    RENTAL_PACKS, TAIPEI, booking_store, calendar_months_after)

PRODUCTS = set(COURSE_LESSONS) | set(COURSE_POINTS) | set(RENTAL_PACKS) | set(RENTAL_MEMBERSHIPS)
COACH = {"cong": "叢宇", "zhen": "震宇", "lenna": "Lenna"}


def issue(product, day, order_id, unit):
    start = day
    if product in RENTAL_MEMBERSHIPS:
        _, quota, months = RENTAL_MEMBERSHIPS[product]
        label = {"monthly-6": "月繳會員", "quarterly-8": "季繳會員", "monthly-10": "年繳會員"}[product]
        periods = [(calendar_months_after(day, i), calendar_months_after(day, i+1)-timedelta(days=1))
                   for i in range(months)]
        if product == "monthly-6":
            periods = [(day, day+timedelta(days=29))]
    else:
        if product in RENTAL_PACKS:
            quota = RENTAL_PACKS[product][0]
            label, end = f"{quota} 小時 / 一年", calendar_months_after(day, 12)
        elif product in COURSE_POINTS:
            quota = 8 if product == "flex-monthly" else COURSE_POINTS[product]
            label = "彈性團班月費方案" if product == "flex-monthly" else f"彈性團班 {quota} 點"
            end = day + timedelta(days=FLEX_DAYS[product]-1)
        elif product == "adult-group":
            label, quota, end = "成人團班", 10, None
        else:
            kind, coach = product.split("-")
            label = COACH[coach] + ("一對一" if kind == "private" else "一對二") + "教練課"
            quota, end = COURSE_LESSONS[product], calendar_months_after(day, 6)
        periods = [(start, end)]
    return [dict(ticket=label, product=product, total=str(quota), remaining=str(quota),
                 issued_at=day.isoformat(), valid_from=start.isoformat(), expiry=end.isoformat() if end else None,
                 order_id=order_id, unit=unit, price=str(PRICES[product])) for start, end in periods]


def collect(url, body, renewal, actor):
    try:
        order_id = str(UUID(body["id"]))
    except (TypeError, ValueError, KeyError, AttributeError):
        return {"error": "訂單編號無效。"}, 400
    with booking_store(None, url, write=True) as (db, table, _, lock):
        version, raw = db.execute(f"select version,data from {table} where id=1{lock}").fetchone()
        state = json.loads(raw)
        orders = state["checkoutOrders"]
        order = next((o for o in orders if o["id"] == order_id), None)
        if renewal:
            qty, product = body.get("quantity"), body.get("product")
            if type(qty) is not int or not 1 <= qty <= 30 or not isinstance(product,str) or product not in PRODUCTS:
                return {"error": "請選商品及有效數量。"}, 400
            source = "legacy:" + str(body.get("phone", ""))
            ids = [product]*qty
            if order and (order.get("source") != "desk-renewal" or order.get("registryMember") != source or order["ids"] != ids):
                return {"error": "訂單編號已使用。"}, 409
            if not order and any(o.get("registryMember")==source and product in o["ids"] and not o.get("confirmedAt") for o in orders):
                return {"error": "此會員已有同商品的待付款訂單，請至訂單管理核對並收款。"}, 409
        else:
            if not order or order.get("source") != "member-shop":
                return {"error": "找不到正式會員訂單。"}, 404
            source, ids = order["registryMember"], order["ids"]
        if order and order.get("confirmedAt"):
            if not order.get("registryIssuedAt"):
                return {"error":"這筆舊單已收款，請核對既有票券再補發。"},409
            return {"state":state,"version":version},200
        row=db.execute("select record from unigo_members.imported_members where source_id=%s for update",(source,)).fetchone()
        if not row or not ids or any(p not in PRODUCTS for p in ids):
            return {"error":"會員或商品不存在。"},400
        member=row[0]
        total=order["total"] if order else sum(PRICES[p] for p in ids)
        amount,method,last=body.get("amount"),body.get("method"),body.get("transferLastFive","")
        if type(amount) is not int or not 0<=amount<=total or method not in ("transfer","cash","ichef"):
            return {"error":"請核對實收金額與付款方式。"},400
        if method=="transfer" and not (isinstance(last,str) and len(last)==5 and last.isascii() and last.isdigit()):
            return {"error":"請輸入匯款帳號後五碼。"},400
        if method=="ichef" and any(p in COURSE_LESSONS or p in COURSE_POINTS for p in ids):
            return {"error":"課程收款請選現金或轉帳。"},400
        now=datetime.now(TAIPEI)
        stamp=now.isoformat(timespec="seconds")
        if not order:
            order=dict(id=order_id, ids=ids, source="desk-renewal", registryMember=source, memberName=member["name"],total=total,createdAt=stamp)
            orders.append(order)
        for unit,product in enumerate(ids):
            member.setdefault("tickets",[]).extend(issue(product,now.date(),order_id,unit))
        order.update(confirmedAt=stamp,confirmedBy=actor,receivedAmount=amount,paymentMethod=method,
                     registryIssuedAt=stamp,pendingItems=[])
        if method=="transfer": order["transferLastFive"]=last
        db.execute("update unigo_members.imported_members set record=%s::jsonb where source_id=%s",(json.dumps(member),source))
        db.execute(f"update {table} set version=%s,data=%s where id=1",(version+1,json.dumps(state)))
        return {"state":state,"version":version+1,"member":member},200
