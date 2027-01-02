import unittest
from datetime import datetime
from uuid import uuid4

from member_booking import TAIPEI, apply_member_booking


class DeskCashTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 1, 12, tzinfo=TAIPEI)
        self.state = {"items": []}
        self.member = {"name": "測試", "tickets": [
            {"ticket": "會員盃獨家優惠", "remaining": "6", "expiry": "2026-12-31"}]}
        self.body = dict(action="book", id=str(uuid4()), date="2026-01-03",
                         court=0, start=11, hours=1, payment="pos-cash")

    def book(self, **changes):
        return apply_member_booking(self.state, self.member, "legacy:test", self.body | changes, self.now)[0]

    def test_cash_booking(self):
        self.assertEqual(self.book(), 200)
        self.assertEqual(self.book(), 200)
        self.assertEqual(len(self.state["items"]), 1)
        item = self.state["items"][0]
        self.assertEqual((item["payment"], item["cost"], item["registryAllocations"]), ("pos-cash", 0, []))
        self.assertEqual(self.book(id=str(uuid4())), 409)
        self.assertEqual(self.book(action="cancel"), 200)
        self.assertEqual(item["refundedPoints"], 0)
        self.assertEqual(self.member["tickets"][0]["remaining"], "6")

    def test_no_tickets(self):
        self.member["tickets"] = []
        self.assertEqual(self.book(start=19), 409)
        self.assertEqual(self.book(), 200)

    def test_guardrails(self):
        self.assertEqual(apply_member_booking(self.state, self.member, "legacy:test", self.body,
                                              self.now, self_service=True)[0], 400)
        self.assertEqual(self.book(ticket=0), 400)
        self.assertEqual(self.book(payment="unknown"), 400)
        del self.body["payment"]
        self.assertEqual(self.book(), 400)
        self.assertEqual(self.book(ticket=0), 200)
        self.assertEqual(self.member["tickets"][0]["remaining"], "4")
        self.assertEqual(self.book(action="cancel"), 200)
        self.assertEqual(self.member["tickets"][0]["remaining"], "6")
