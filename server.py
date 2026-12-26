import argparse
from calendar import monthrange
from contextlib import closing, contextmanager
from copy import deepcopy
import json
import os
import sqlite3
import uuid
import io
import zipfile
from tempfile import NamedTemporaryFile
from datetime import date, datetime, time, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TAIPEI = timezone(timedelta(hours=8))
RENTAL_PACKS = {"rental-20": (20, 16000), "rental-40": (40, 30000),
                "rental-60": (60, 42000), "rental-100": (100, 60000)}
RENTAL_MEMBERSHIPS = {
    "monthly-6": ("month", 6, 1), "quarterly-8": ("quarter", 8, 3), "monthly-10": ("year", 10, 12)
}
RENTAL_PRODUCTS = {*RENTAL_PACKS, *RENTAL_MEMBERSHIPS}
COURSE_LESSONS = {"private-cong": 10, "private-zhen": 10, "pair-cong": 10, "pair-zhen": 10, "private-lenna": 10, "pair-lenna": 10, "adult-group": 10}
COURSE_POINTS = {"flex-20": 20, "flex-40": 40, "flex-60": 60, "flex-100": 100, "flex-monthly": 8 * 9}
FLEX_DAYS = {"flex-20": 30, "flex-40": 60, "flex-60": 90, "flex-100": 120, "flex-monthly": 30}
TOP_UP_PLANS = {
    "top-up-silver": (15000, 750, 3), "top-up-platinum": (28000, 2800, 6),
    "top-up-gold": (50000, 7500, 18), "top-up-black": (160000, 40000, 18),
}
RENTAL_PRODUCTS.update(TOP_UP_PLANS)
TOP_UP_RATES = {"top-up-silver": 800, "top-up-platinum": 700, "top-up-gold": 600, "top-up-black": 500}
PRIVATE_LESSON_TERMS_VERSION = "private-lessons-v1"
ADULT_GROUP_TERMS_VERSION = "adult-group-v1"
PRICES = {
    "private-cong": 30000, "private-zhen": 26000, "pair-cong": 36000, "pair-zhen": 32000,
    "private-lenna": 20000, "pair-lenna": 24000,
    "adult-group": 10000, "flex-20": 3000, "flex-40": 5000, "flex-60": 7200,
    "flex-100": 11500, "flex-monthly": 6000, "monthly-6": 4280, "quarterly-8": 12000, "monthly-10": 45600,
    **{key: points for key, (points, _, _) in TOP_UP_PLANS.items()},
    **{key: price for key, (_, price) in RENTAL_PACKS.items()},
}
ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css")}


def calendar_months_after(day, months):
    year, month_index = divmod(day.year * 12 + day.month - 1 + months, 12)
    month = month_index + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def top_up_credit(product, start):
    points, bonus, months = TOP_UP_PLANS[product]
    return {"product": product, "points": points, "bonus": bonus, "from": start.isoformat(),
            "until": calendar_months_after(start, months).isoformat()}


def seed():
    today = datetime.now(TAIPEI).date()
    demo = today + timedelta(days=2)
    if demo.weekday() == 6:
        demo += timedelta(days=1)
    start = 11 if demo.weekday() == 5 else 13
    return {
        "points": [5, 4, 3], "lessons": [8, 6, 5], "availability": {},
        "memberships": {}, "planPoints": {}, "checkoutOrders": [],
        "items": [
            {"id": "class-demo", "kind": "團體課", "date": demo.isoformat(), "court": 3,
             "start": start, "end": start + 1, "coach": 0, "students": [0, 1, 2]},
            {"id": "finished-demo", "kind": "一對二", "date": (today - timedelta(days=3)).isoformat(),
             "court": 0, "start": 14, "end": 15, "coach": 0, "students": [0, 1]},
        ],
    }


def safe_strings(value):
    if isinstance(value, str):
        return not any(char in value for char in '<>&"\'')
    if isinstance(value, list):
        return all(map(safe_strings, value))
    if isinstance(value, dict):
        return all(safe_strings(key) and safe_strings(item) for key, item in value.items())
    return True


def cancel_flex_enrollment(item, enrollment, balance, now, refund):
    returned = 9 if refund else 0
    member = enrollment["member"]
    enrollment.update(cancelledAt=now.isoformat(timespec="seconds"), returnedPoints=returned)
    item["students"].remove(member)
    balance[member] += returned


def group_cancellation(state, path, body):
    item = next((entry for entry in state["items"] if entry["id"] == body.get("id")), None)
    whole_class = path == "/api/classes/cancel"
    if not item or item.get("kind") not in ("團體課", "彈性團班"):
        return 404, "查無團班課程。"
    if whole_class and item["kind"] != "彈性團班":
        return 400, "只有彈性團班可使用未成班取消。"
    if item.get("cancelledAt"):
        return 200, None
    now = datetime.now(TAIPEI)
    day = date.fromisoformat(item["date"])
    start = datetime.combine(day, time(), TAIPEI) + timedelta(hours=item["start"])
    if start <= now:
        return 409, "課程已開始，無法取消預約。"
    if whole_class:
        balance = state.setdefault("flexPoints", [0, 0, 0])
        for entry in item.get("flexEnrollments", []):
            if not entry.get("cancelledAt"):
                cancel_flex_enrollment(item, entry, balance, now, True)
        for enrollment in item.get("registryFlex", []):
            if not enrollment.get("cancelled"):
                enrollment.update(cancelled=now.isoformat(timespec="seconds"), refunded=True)
        item.update(cancelledAt=now.isoformat(timespec="seconds"), cancellationReason="未成班")
        return 200, None
    member = body.get("member")
    if type(member) is not int or not 0 <= member < 3:
        return 400, "請選擇學員。"
    if item["kind"] == "彈性團班":
        return flex_action(state, "/api/flex/cancel", body)
    if member not in item.get("students", []):
        return 200, None
    charge = body.get("chargeLesson")
    if type(charge) is not bool:
        return 400, "請選擇是否扣 1 堂。"
    if charge and state["lessons"][member] < 1:
        return 409, "學員堂數不足，請先處理課卡餘額再登記請假。"
    item["students"].remove(member)
    state["lessons"][member] -= int(charge)
    item.setdefault("groupAbsences", []).append({
        "member": member, "cancelledAt": now.isoformat(timespec="seconds"), "chargedLessons": int(charge)
    })
    return 200, None


def flex_action(state, path, body):
    member = body.get("member")
    if type(member) is not int or not 0 <= member < 3:
        return 400, "請選擇會員。"
    item = next((entry for entry in state["items"] if entry["id"] == body.get("id")), None)
    if not item or item.get("kind") != "彈性團班" or item.get("cancelledAt"):
        return 404, "這堂彈性團班目前無法預約。"
    day = date.fromisoformat(item["date"])
    start = datetime.combine(day, time(), TAIPEI) + timedelta(hours=item["start"])
    now = datetime.now(TAIPEI)
    if start <= now:
        return 409, "課程已開始。"
    roster = item.setdefault("students", [])
    enrollments = item.setdefault("flexEnrollments", [])
    balance = state.setdefault("flexPoints", [0, 0, 0])
    if path == "/api/flex/cancel":
        enrollment = next((entry for entry in reversed(enrollments)
                           if entry["member"] == member and not entry.get("cancelledAt")), None)
        if not enrollment:
            return 200, None
        cancel_flex_enrollment(item, enrollment, balance, now, start - now >= timedelta(hours=24))
        return 200, None
    if member in roster:
        return 200, None
    if len(roster) + len(item.get("registryStudents") or []) >= min(item["capacity"], 4):
        return 409, "名額已滿。"
    spent = {}
    for session in state["items"]:
        for entry in session.get("flexEnrollments", []):
            if entry["member"] == member and not entry.get("returnedPoints"):
                for order_id, product, amount in entry["allocations"]:
                    key = (order_id, product)
                    spent[key] = spent.get(key, 0) + amount
    lots = []
    for order in state["checkoutOrders"]:
        if order["member"] != member or not order.get("courseIssuedAt"):
            continue
        paid = date.fromisoformat(order["confirmedAt"][:10])
        for product in order["ids"]:
            if product in FLEX_DAYS:
                expiry = paid + timedelta(days=FLEX_DAYS[product]-1)
                key = (order["id"], product)
                if paid <= day <= expiry:
                    lots.append((expiry, key, COURSE_POINTS[product] - spent.get(key, 0)))
    needed = 9
    allocations = []
    monthly_fallback = None
    for _, (order_id, product), available in sorted(lots):
        if product == "flex-monthly":
            if available < 9:
                continue
            if needed < 9:
                monthly_fallback = monthly_fallback or [order_id, product, 9]
                continue
        use = min(needed, max(available, 0))
        if use:
            allocations.append([order_id, product, use])
            needed -= use
        if not needed:
            break
    if needed and monthly_fallback:
        allocations = [monthly_fallback]
        needed = 0
    if needed or balance[member] < 9:
        return 409, "上課當日須有有效的 1 堂月費方案課程或 9 點彈性團班點數。"
    roster.append(member)
    balance[member] -= 9
    enrollments.append({"member": member, "allocations": allocations,
                        "bookedAt": now.isoformat(timespec="seconds")})
    return 200, None


def validate_top_up_bookings(items, state):
    credits = {
        (order["member"], f'top-up:{order["id"]}:{credit["product"]}'): credit
        for order in state["checkoutOrders"] for credit in order.get("topUpCredits", [])
    }
    old_items = {item["id"]: item for item in state["items"]}
    new_items = {item["id"]: item for item in items}
    used = {}
    now = datetime.now(TAIPEI)
    today = now.date().isoformat()
    hour = now.hour + now.minute / 60 + now.second / 3600
    for item_id, old in old_items.items():
        if str(old.get("payment", "")).startswith("top-up:") and (
                old.get("cancelledAt") or old["date"] < today
                or (old["date"] == today and old["start"] <= hour)):
            if new_items.get(item_id) != old:
                return False
    for item in items:
        payment = item.get("payment")
        if not isinstance(payment, str) or not payment.startswith("top-up:"):
            continue
        member = item.get("member")
        if type(member) is not int:
            return False
        key = member, payment
        credit = credits.get(key)
        duration = item["end"] - item["start"]
        if (not credit or item.get("kind") != "場租" or item["court"] >= 2
                or not float(duration).is_integer()
                or not credit["from"] <= item["date"] <= credit["until"]
                or item.get("cost") != TOP_UP_RATES[credit["product"]] * duration):
            return False
        old = old_items.get(item["id"])
        if item != old and (today > credit["until"] or item["date"] < today
                            or (item["date"] == today and item["start"] <= hour)):
            return False
        refund = item.get("refundedPoints", 0)
        if item.get("cancelledAt") and item != old:
            expected = item["cost"] if today < item["date"] else item["cost"] * 7 // 10
            if not old or old.get("cancelledAt") or old != {
                    key: value for key, value in item.items() if key not in ("cancelledAt", "refundedPoints")
            } or refund != expected or item["cancelledAt"][:10] != today:
                return False
        elif not item.get("cancelledAt") and refund:
            return False
        used[key] = used.get(key, 0) + item["cost"] - refund
        if used[key] > credit["points"] + credit["bonus"]:
            return False
    return True


def validate_schedule(items, existing_items):
    existing_by_id = {item["id"]: item for item in existing_items}
    incoming_registry = {item.get("id"): item for item in items
                         if isinstance(item, dict) and isinstance(item.get("id"), str) and item.get("registryMember")}
    existing_registry = {key: item for key, item in existing_by_id.items() if item.get("registryMember")}
    incoming_lessons = {item.get("id"): item for item in items
                        if isinstance(item, dict) and isinstance(item.get("id"), str)
                        and item.get("registryStudents")}
    existing_lessons = {key: item for key, item in existing_by_id.items() if item.get("registryStudents")}
    if incoming_registry != existing_registry or incoming_lessons != existing_lessons:
        return False
    class_kinds = ("一對一", "一對二", "團體課", "彈性團班")
    ids = set()
    for i, item in enumerate(items):
        if (not isinstance(item, dict) or not isinstance(item.get("id"), str)
                or item["id"] in ids or type(item.get("court")) is not int
                or not 0 <= item["court"] < 5 or not isinstance(item.get("date"), str)
                or any(type(item.get(key)) not in (int, float) for key in ("start", "end"))
                or not 0 <= item["start"] < item["end"] <= 24):
            return False
        previous = existing_by_id.get(item["id"], {})
        if (item.get("kind") == "場租" and item["court"] >= 3
                and (item.get("payment", "ticket") in ("ticket", "registry-ticket")
                     or item.get("bookingSource") == "member")
                and any(item.get(field) != previous.get(field) for field in
                        ("kind", "court", "date", "start", "end", "member", "payment", "bookingSource"))):
            return False
        if item.get("pairRepresentative") is True:
            students = item.get("students")
            if (item.get("kind") != "一對二" or not isinstance(students, list) or len(students) != 1
                    or type(students[0]) is not int or not 0 <= students[0] < 3
                    or any(charged not in students for charged in item.get("charged", []))):
                return False
        if (item.get("registryFlex", []) != previous.get("registryFlex", [])
                or item.get("flexEnrollments", []) != previous.get("flexEnrollments", [])
                or item.get("groupAbsences", []) != previous.get("groupAbsences", [])):
            return False
        if item.get("groupAbsences") and (item.get("kind") != "團體課" or any(
                entry["member"] in item.get("students", []) for entry in item["groupAbsences"])):
            return False
        if previous.get("cancellationReason") == "未成班" and item != previous:
            return False
        if item.get("kind") == "彈性團班":
            capacity = item.get("capacity")
            roster = item.get("students")
            if (type(capacity) is not int or not 1 <= capacity <= 100
                    or (capacity > 4 and capacity != previous.get("capacity"))
                    or not isinstance(roster, list)
                    or roster != previous.get("students", [])
                    or len(roster) + len(item.get("registryStudents") or []) > capacity):
                return False
            try:
                date.fromisoformat(item["date"])
            except ValueError:
                return False
        if (previous.get("flexEnrollments") or previous.get("registryFlex")) and (
                item.get("kind") != "彈性團班" or item.get("cancelledAt") != previous.get("cancelledAt")
                or any(item[key] != previous[key] for key in ("date", "start", "end"))):
            return False
        if item.get("kind") in class_kinds and item["end"] - item["start"] not in (1, 2):
            previous = existing_by_id.get(item["id"])
            if (not previous or previous.get("kind") != item["kind"]
                    or previous["end"] - previous["start"] != item["end"] - item["start"]):
                return False
        ids.add(item["id"])
        if item.get("cancelledAt"):
            continue
        for other in items[:i]:
            if other.get("cancelledAt"):
                continue
            same_resource = item["court"] == other["court"] or (
                item.get("coach") is not None and item.get("coach") == other.get("coach"))
            if not (same_resource and item["date"] == other["date"]
                    and item["start"] < other["end"] and item["end"] > other["start"]):
                continue
            if "暫停自助預約" in (item.get("kind"), other.get("kind")):
                pause, booking = (item, other) if item.get("kind") == "暫停自助預約" else (other, item)
                if booking.get("kind") == "暫停自助預約":
                    return False
                # New pauses preserve existing bookings. Only new or moved self-bookings are rejected.
                if booking.get("bookingSource") == "member" and booking.get("kind") == "場租":
                    previous_booking = existing_by_id.get(booking["id"], {})
                    if any(booking[key] != previous_booking.get(key) for key in ("date", "court", "start", "end")):
                        return False
                continue
            return False
    return all(item["id"] in ids or not (item.get("flexEnrollments") or item.get("registryFlex") or item.get("groupAbsences")
                                         or item.get("cancellationReason") == "未成班") for item in existing_items)


BOOKING_KINDS = {"場租", "一對一", "一對二", "團體課", "彈性團班"}


def booking_snapshots(items):
    keys = ("id", "kind", "date", "court", "start", "end", "member", "students", "coach",
            "payment", "planId", "pairRepresentative", "cost", "refundedPoints", "cancelledAt", "cancellationReason",
            "groupAbsences", "flexEnrollments", "charged", "registryMember", "registryTicket", "registryName",
            "registryStudents", "registryFlex")
    return {item["id"]: {key: item[key] for key in keys if key in item}
            for item in items if item.get("kind") in BOOKING_KINDS}


def append_booking_history(state, previous):
    current = booking_snapshots(state["items"])
    events = []
    stamp = datetime.now(TAIPEI).isoformat(timespec="seconds")
    for key in dict.fromkeys((*previous, *current)):
        before, after = previous.get(key), current.get(key)
        if before == after:
            continue
        if before is None:
            action = "新增預約"
        elif after is None or (after.get("cancelledAt") and not before.get("cancelledAt")):
            action = "取消預約"
        elif any(before.get(field) != after.get(field) for field in ("date", "court", "start", "end")):
            action = "預約改期"
        elif before.get("students") != after.get("students"):
            action = "學員名單異動"
        elif before.get("charged") != after.get("charged"):
            action = "課後扣堂"
        else:
            action = "更新預約"
        events.append({"at": stamp, "action": action, "before": before, "after": after})
    if events:
        state.setdefault("bookingHistory", []).extend(events)


@contextmanager
def booking_store(database, database_url=None, write=False):
    if database_url:
        import psycopg

        with psycopg.connect(database_url, connect_timeout=5, prepare_threshold=None) as db:
            yield db, "unigo_demo.state", "%s", " for update" if write else ""
    else:
        with closing(sqlite3.connect(database)) as db, db:
            if write:
                db.execute("begin immediate")
            yield db, "demo", "?", ""


class Handler(BaseHTTPRequestHandler):
    def response(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def reply(self, status, payload):
        return self.response(status, json.dumps(payload, ensure_ascii=False).encode(), "application/json")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/member-files" and os.environ.get("UNIGO_MEMBER_UPLOAD_DIR"):
            return self.response(200, (ROOT / "migration_upload.html").read_bytes(), "text/html")
        import_enabled = bool(os.environ.get("UNIGO_MEMBER_IMPORT_DB"))
        if path == "/desk/member-import.sql" and import_enabled:
            script = Path(os.environ["UNIGO_MEMBER_IMPORT_DB"]).with_name("member-import.sql")
            if script.is_file():
                return self.response(200, script.read_bytes(), "text/plain")
            return self.send_error(404)
        if path == "/api/desk/imported-members" and import_enabled:
            snapshot = Path(os.environ["UNIGO_MEMBER_IMPORT_DB"]).with_name("desk-migration.json")
            if snapshot.is_file():
                return self.response(200, snapshot.read_bytes(), "application/json")
            return self.reply(404, {"error": "目前沒有櫃檯移轉資料。"})
        if path in ("/member-import-test", "/desk/imported-members") and import_enabled:
            page = (ROOT / "member_import.html").read_text()
            if path == "/desk/imported-members":
                page = page.replace("<main>", '<main data-lookup-only>')
            return self.response(200, page.encode(), "text/html")
        if path == "/import-preview":
            preview = os.environ.get("UNIGO_IMPORT_PREVIEW")
            if not preview or not Path(preview).is_file():
                return self.send_error(404)
            return self.response(200, Path(preview).read_bytes(), "text/html")
        downloads = {
            "/downloads/unigo-moonshot.zip": "UNIGO_DOWNLOAD_ARCHIVE",
            "/downloads/unigo-vercel.zip": "UNIGO_VERCEL_ARCHIVE",
            "/downloads/unigo-flex-monthly.zip": "UNIGO_FLEX_MONTHLY_ARCHIVE",
            "/downloads/unigo-desk-login.zip": "UNIGO_DESK_LOGIN_ARCHIVE",
        }
        if path in downloads:
            archive = os.environ.get(downloads[path])
            if not archive or not Path(archive).is_file():
                return self.send_error(404)
            body = Path(archive).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{Path(path).name}"')
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "private, no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/state":
            with booking_store(self.server.database, getattr(self.server, "database_url", None)) as (db, table, _, _):
                version, data = db.execute(f"select version, data from {table} where id=1").fetchone()
            return self.reply(200, {"version": version, "state": json.loads(data)})
        if path in ASSETS:
            file, content_type = ASSETS[path]
            body = (ROOT / file).read_bytes()
            if file == "index.html" and import_enabled:
                link = '<div class="panel" id="desk-import-lookup"><a href="/desk/imported-members">查詢匯入的會員與票券</a></div>'
                body = body.replace(b"<!-- desk-import-lookup -->", link.encode())
            return self.response(200, body, content_type)
        self.send_error(404)

    def upload_migration_file(self, folder, filename):
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = 0
        if not 0 < size <= 20_000_000:
            return self.reply(413, {"error": "請選擇 20 MB 以下的 Excel 檔案。"})
        if self.headers.get_content_type() != "application/octet-stream":
            return self.reply(415, {"error": "請從會員名單上傳頁選擇檔案。"})
        content = self.rfile.read(size)
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as archive:
                archive.getinfo("xl/workbook.xml")
        except (KeyError, zipfile.BadZipFile):
            return self.reply(400, {"error": "請選擇有效的 .xlsx 檔案。"})
        destination = Path(folder) / filename
        with NamedTemporaryFile(dir=folder) as pending:
            pending.write(content)
            pending.flush()
            try:
                os.link(pending.name, destination)
            except FileExistsError:
                return self.reply(409, {"error": "已收到這個來源的檔案。"})
        return self.reply(201, {"saved": True})

    def do_POST(self):
        upload_folder = os.environ.get("UNIGO_MEMBER_UPLOAD_DIR")
        upload_names = {"/member-files/ichef": "ichef.xlsx", "/member-files/kkl": "kkl.xlsx"}
        if upload_folder and self.path in upload_names:
            return self.upload_migration_file(upload_folder, upload_names[self.path])
        import_path = self.path == "/api/member-import-test"
        import_db = os.environ.get("UNIGO_MEMBER_IMPORT_DB")
        if import_path and not import_db:
            return self.reply(404, {"error": "此環境未開放會員匯入測試。"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if self.headers.get_content_type() != "application/json" or not 0 < length <= (2_700_000 if import_path else 500_000):
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self.reply(400, {"error": "無法讀取試用資料。"})
        if import_path:
            from member_import import import_request

            try:
                result = import_request(import_db, body, datetime.now(TAIPEI).isoformat(timespec="seconds"))
            except ValueError as error:
                return self.reply(400, {"error": str(error)})
            return self.reply(200, result)
        with booking_store(self.server.database, getattr(self.server, "database_url", None), write=True) as store:
            db, table, placeholder, lock = store
            version, data = db.execute(f"select version, data from {table} where id=1{lock}").fetchone()
            state = json.loads(data)
            previous_bookings = deepcopy(booking_snapshots(state["items"]))
            if self.path == "/api/state":
                if body.get("version") != version:
                    return self.reply(409, {"version": version, "state": state,
                                            "error": "資料已更新，請確認最新時段後再試一次。"})
                incoming = body.get("state")
                keys = ("points", "lessons", "items", "availability", "memberships", "planPoints")
                if (not isinstance(incoming, dict) or any(key not in incoming for key in keys)
                        or not safe_strings(incoming)
                        or any(not isinstance(incoming[key], list) or len(incoming[key]) != 3
                               or any(type(n) is not int or n < 0 for n in incoming[key])
                               for key in ("points", "lessons"))
                        or any(not isinstance(incoming[key], dict)
                               for key in ("availability", "memberships", "planPoints"))
                        or not isinstance(incoming["items"], list)
                        or not validate_schedule(incoming["items"], state["items"])
                        or not validate_top_up_bookings(incoming["items"], state)):
                    return self.reply(400, {"error": "排程或餘額資料無效。"})
                state.update({key: incoming[key] for key in keys})
            elif self.path == "/api/orders/issue-rental-at-desk":
                member, product = body.get("member"), body.get("product")
                amount, reference = body.get("amount"), body.get("reference")
                try:
                    record_id = str(uuid.UUID(body.get("id", "")))
                except (AttributeError, TypeError, ValueError):
                    return self.reply(400, {"error": "請重新整理後再試。"})
                if (type(member) is not int or not 0 <= member < len(state["points"])
                        or not isinstance(product, str) or product not in RENTAL_PRODUCTS
                        or type(amount) is not int or not 0 <= amount <= PRICES[product]
                        or not isinstance(reference, str) or not 0 < len(reference.strip()) <= 80
                        or not safe_strings(reference)):
                    return self.reply(400, {"error": "請確認會員、球位方案、實收金額和 iCHEF 單號。"})
                reference = reference.strip()
                previous = next((record for record in state["checkoutOrders"] if record["id"] == record_id), None)
                if previous:
                    if (previous.get("ichefReference"), previous.get("member"), previous.get("ids"),
                            previous.get("receivedAmount")) == (reference, member, [product], amount):
                        return self.reply(200, {"version": version, "state": state})
                    return self.reply(409, {"error": "這筆登記已使用，請重新整理。"})
                if any(record.get("ichefReference") == reference and record["member"] == member and
                       record["ids"] == [product] for record in state["checkoutOrders"]):
                    return self.reply(409, {"error": "這位會員的這項商品已用相同 iCHEF 單號發放。"})
                now = datetime.now(TAIPEI)
                today = now.date()
                stamp = now.isoformat(timespec="seconds")
                record = {"id": record_id, "ids": [product], "member": member,
                          "total": PRICES[product], "receivedAmount": amount, "paymentMethod": "ichef",
                          "createdAt": stamp, "confirmedAt": stamp, "confirmedBy": "試用櫃檯",
                          "source": "desk", "ichefReference": reference}
                if product in RENTAL_PACKS:
                    points = RENTAL_PACKS[product][0]
                    state["points"][member] += points
                    record["issuedPoints"] = points
                elif product in TOP_UP_PLANS:
                    record.update(topUpCredits=[top_up_credit(product, today)], topUpIssuedAt=stamp)
                else:
                    plan_type, points, months = RENTAL_MEMBERSHIPS[product]
                    current = state["memberships"].get(str(member))
                    if current and current["until"] >= today.isoformat():
                        return self.reply(409, {"error": "會員仍有有效的球位方案，請於方案到期後再開通。"})
                    expiry = today + timedelta(days=29) if plan_type == "month" else calendar_months_after(today, months)
                    state["memberships"][str(member)] = {"id": record_id, "type": plan_type,
                        "from": today.isoformat(), "until": expiry.isoformat(), "purchasedOn": today.isoformat()}
                    state["planPoints"][record_id] = points
                state["checkoutOrders"].append(record)
            elif self.path == "/api/orders":
                ids, member, order_id = body.get("ids"), body.get("member"), body.get("id")
                if (type(member) is not int or not 0 <= member < 3 or not isinstance(ids, list)
                        or not ids or not all(isinstance(item, str) and item in PRICES for item in ids)
                        or len(set(ids)) != len(ids) or not isinstance(order_id, str)):
                    return self.reply(400, {"error": "訂單資料無效。"})
                try:
                    order_id = str(uuid.UUID(order_id))
                except ValueError:
                    return self.reply(400, {"error": "訂單編號無效。"})
                if any(order["id"] == order_id for order in state["checkoutOrders"]):
                    return self.reply(200, {"version": version, "state": state})
                if any(item in RENTAL_PRODUCTS for item in ids):
                    return self.reply(400, {"error": "球位方案請直接至 MOONSHOT 櫃檯詢問購買。"})
                needs_consent = any(item.startswith(("private-", "pair-")) for item in ids)
                if needs_consent and body.get("termsVersion") != PRIVATE_LESSON_TERMS_VERSION:
                    return self.reply(400, {"error": "請先閱讀並同意個人課使用須知。"})
                needs_adult_terms = "adult-group" in ids
                if needs_adult_terms and body.get("adultTermsVersion") != ADULT_GROUP_TERMS_VERSION:
                    return self.reply(400, {"error": "請先閱讀並同意成人團班課程使用須知。"})
                required_versions = []
                for products, terms_version, title in (
                    (COURSE_POINTS, "flex-group-v1", "彈性團班使用須知"),
                    (("monthly-6", "quarterly-8", "monthly-10"), "rental-membership-v1", "會員方案使用須知"),
                    (TOP_UP_PLANS, "top-up-v1", "儲值會員使用須知"),
                ):
                    if not any(product in products for product in ids):
                        continue
                    accepted_versions = body.get("acceptedTermsVersions")
                    if not isinstance(accepted_versions, list) or terms_version not in accepted_versions:
                        return self.reply(400, {"error": f"請先閱讀並同意{title}。"})
                    required_versions.append(terms_version)
                created_at = datetime.now(TAIPEI).isoformat(timespec="seconds")
                order = {"id": order_id, "ids": ids, "member": member,
                         "total": sum(PRICES[item] for item in ids), "createdAt": created_at}
                if needs_consent:
                    order.update(termsVersion=PRIVATE_LESSON_TERMS_VERSION, termsAcceptedAt=created_at)
                if needs_adult_terms:
                    order.update(adultTermsVersion=ADULT_GROUP_TERMS_VERSION, adultTermsAcceptedAt=created_at)
                if required_versions:
                    order.update(acceptedTermsVersions=required_versions, checkoutTermsAcceptedAt=created_at)
                state["checkoutOrders"].append(order)
            elif self.path == "/api/orders/confirm":
                order = next((item for item in state["checkoutOrders"] if item["id"] == body.get("id")), None)
                if order is None:
                    return self.reply(404, {"error": "查無訂單。"})
                if order.get("registryMember"):
                    return self.reply(409, {"error": "請重新整理，使用正式會員收款並發券。"})
                if "confirmedAt" in order:
                    return self.reply(200, {"version": version, "state": state})
                amount, method = body.get("amount"), body.get("method")
                if type(amount) is not int or not 0 <= amount <= order["total"]:
                    return self.reply(400, {"error": "實收金額須為 0 到訂單原價之間的整數。"})
                if method not in ("transfer", "cash", "ichef"):
                    return self.reply(400, {"error": "請選擇入帳方式。"})
                if method == "ichef" and any(item in COURSE_LESSONS or item in COURSE_POINTS for item in order["ids"]):
                    return self.reply(400, {"error": "iCHEF 入帳只適用於球位商品訂單。"})
                last_five = body.get("transferLastFive")
                if method == "transfer" and (
                    not isinstance(last_five, str) or len(last_five) != 5
                    or not last_five.isascii() or not last_five.isdigit()
                ):
                    return self.reply(400, {"error": "請輸入匯款帳號後 5 碼。"})

                points = sum(RENTAL_PACKS[item][0] for item in order["ids"] if item in RENTAL_PACKS)
                manual_items = [item for item in order["ids"] if item not in RENTAL_PACKS]
                registry_order = order.get("source") == "member-shop"
                if not registry_order:
                    state["points"][order["member"]] += points
                order.update(confirmedAt=datetime.now(TAIPEI).isoformat(timespec="seconds"),
                             confirmedBy="櫃檯" if registry_order else "試用櫃檯",
                             receivedAmount=amount, paymentMethod=method, issuedPoints=points,
                             pendingItems=[] if registry_order else manual_items)
                if method == "transfer":
                    order["transferLastFive"] = last_five
            elif self.path == "/api/orders/issue-top-up":
                order = next((item for item in state["checkoutOrders"] if item["id"] == body.get("id")), None)
                if not order or not order.get("confirmedAt"):
                    return self.reply(409, {"error": "請先確認儲值訂單收款。"})
                if order.get("topUpCredits"):
                    return self.reply(200, {"version": version, "state": state})
                pending = order.get("pendingItems", [])
                credits = []
                start = date.fromisoformat(order["confirmedAt"][:10])
                for product in pending:
                    if product not in TOP_UP_PLANS:
                        continue
                    credits.append(top_up_credit(product, start))
                if not credits:
                    return self.reply(400, {"error": "這筆訂單沒有待開通的儲值專案。"})
                order.update(topUpCredits=credits,
                             topUpIssuedAt=datetime.now(TAIPEI).isoformat(timespec="seconds"),
                             pendingItems=[item for item in pending if item not in TOP_UP_PLANS])
            elif self.path == "/api/orders/issue-courses":
                order = next((item for item in state["checkoutOrders"] if item["id"] == body.get("id")), None)
                if order is None:
                    return self.reply(404, {"error": "查無訂單。"})
                if not order.get("confirmedAt"):
                    return self.reply(409, {"error": "請先確認收款。"})
                if order.get("source") == "member-shop":
                    return self.reply(409, {"error": "此訂單請依正式會員的課券流程處理。"})
                if order.get("courseIssuedAt"):
                    return self.reply(200, {"version": version, "state": state})
                pending = order.get("pendingItems", [])
                lessons = sum(COURSE_LESSONS.get(item, 0) for item in pending)
                flex_points = sum(COURSE_POINTS.get(item, 0) for item in pending)
                if not lessons and not flex_points:
                    return self.reply(400, {"error": "這筆訂單沒有待發放的課卡。"})
                member = order["member"]
                pair_products = [product for product in pending if product.startswith("pair-") and product in COURSE_LESSONS]
                if pair_products:
                    partner = body.get("pairRecipient")
                    pair_lessons = sum(COURSE_LESSONS[product] for product in pair_products)
                    if body.get("pairRepresentative") is True and partner is None:
                        order.update(pairRepresentative=True, pairIssuedLessons=pair_lessons)
                    else:
                        if type(partner) is not int or not 0 <= partner < len(state["lessons"]) or partner == member:
                            return self.reply(400, {"error": "請選擇代表持券或不同的第二位學員。"})
                        state["lessons"][partner] += pair_lessons
                        order.update(pairRecipient=partner, pairIssuedLessons=pair_lessons, pairIssuedProducts=pair_products)
                state["lessons"][member] += lessons
                state.setdefault("flexPoints", [0, 0, 0])[member] += flex_points
                order.update(
                    pendingItems=[item for item in pending if item not in COURSE_LESSONS and item not in COURSE_POINTS],
                    courseIssuedAt=datetime.now(TAIPEI).isoformat(timespec="seconds"),
                    courseIssuedBy="試用櫃檯",
                    issuedLessons=lessons,
                    issuedFlexPoints=flex_points,
                )
            elif self.path in ("/api/flex/book", "/api/flex/cancel"):
                status, error = flex_action(state, self.path, body)
                if error:
                    return self.reply(status, {"error": error, "version": version, "state": state})
            elif self.path in ("/api/classes/cancel", "/api/classes/leave"):
                status, error = group_cancellation(state, self.path, body)
                if error:
                    return self.reply(status, {"error": error, "version": version, "state": state})
            elif self.path == "/api/orders/refund":
                order = next((item for item in state["checkoutOrders"] if item["id"] == body.get("id")), None)
                if not order or not order.get("confirmedAt"):
                    return self.reply(409, {"error": "只有已收款的訂單可登記退款。"})
                try:
                    receipt_id = str(uuid.UUID(body.get("receiptId", "")))
                    refunded_on = date.fromisoformat(body.get("date", ""))
                    amount, reason = body.get("amount"), body.get("reason")
                    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 200:
                        raise ValueError
                    if type(amount) is not int or amount < 1:
                        raise ValueError
                    if not date.fromisoformat(order["confirmedAt"][:10]) <= refunded_on <= datetime.now(TAIPEI).date():
                        raise ValueError
                except (TypeError, ValueError, AttributeError):
                    return self.reply(400, {"error": "請輸入退款金額、原因及收款日至今天之間的日期。"})
                refunds = order.setdefault("refunds", [])
                if any(refund["id"] == receipt_id for refund in refunds):
                    return self.reply(200, {"version": version, "state": state})
                if sum(refund["amount"] for refund in refunds) + amount > order.get("receivedAmount", order["total"]):
                    return self.reply(409, {"error": "累計退款不能超過原收款金額。"})
                refunds.append({"id": receipt_id, "amount": amount, "date": refunded_on.isoformat(),
                                "reason": reason.strip(), "recordedBy": "試用櫃檯",
                                "recordedAt": datetime.now(TAIPEI).isoformat(timespec="seconds")})
            elif self.path == "/api/orders/adult-start":
                order = next((item for item in state["checkoutOrders"] if item["id"] == body.get("id")), None)
                if not order or not order.get("courseIssuedAt") or "adult-group" not in order["ids"]:
                    return self.reply(404, {"error": "查無已發放的成人團班課卡。"})
                try:
                    first_class = date.fromisoformat(body.get("date", ""))
                except (TypeError, ValueError):
                    return self.reply(400, {"error": "請輸入有效的首次上課日期。"})
                order["adultFirstClass"] = first_class.isoformat()
            else:
                return self.reply(404, {"error": "查無功能。"})
            append_booking_history(state, previous_bookings)
            version += 1
            db.execute(f"update {table} set version={placeholder}, data={placeholder} where id=1",
                       (version, json.dumps(state, ensure_ascii=False)))
            db.commit()
        return self.reply(200, {"version": version, "state": state})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=3000)
    parser.add_argument("--database", default=os.fspath(ROOT.parent / "court-demo.sqlite3"))
    args = parser.parse_args()
    with sqlite3.connect(args.database) as db:
        db.execute("create table if not exists demo (id integer primary key, version integer, data text)")
        db.execute("insert or ignore into demo values (1, 0, ?)", (json.dumps(seed(), ensure_ascii=False),))
    server = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    server.database = args.database
    server.serve_forever()
