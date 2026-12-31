"""Regression tests for LINE returning to a tab with no browser storage."""

import os
import re
import unittest
from html import unescape
from time import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from flask import Flask
from itsdangerous import TimestampSigner

import line_login as login


class StaffLineReturnTest(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.register_blueprint(login.line_login)
        self.origin = "https://staff.example"
        self.callback = "/member/line/callback"
        self.enterContext(patch.object(login, "CALLBACK", self.origin + self.callback))
        self.enterContext(patch.dict(os.environ, LINE_CHANNEL_ID="123", LINE_CHANNEL_SECRET="test-only"))
        self.enterContext(patch.object(login, "randbelow", return_value=12345))
        self.provider = self.enterContext(patch.object(login, "call_line"))
        self.database = self.enterContext(patch.object(login, "member_database"))

        source = app.test_client()
        page = source.get("/staff/line/start", base_url=self.origin)
        self.assertIn(">012345</strong>", page.text)
        url = unescape(re.search(r'id="next" href="([^"]+)"', page.text)[1])
        params = parse_qs(urlsplit(url).query)
        self.assertNotIn("pin", params)
        self.data = {"state": params["state"][0], "code": "one-use-code"}
        # The ID token carries the original nonce, independent of the PIN submitted later.
        self.provider.side_effect = [
            {"id_token": "test-token"},
            {"aud": "123", "nonce": params["nonce"][0], "sub": "U" + "1" * 32},
        ]
        self.tab = app.test_client()

    def post(self, path, data, origin=None):
        return self.tab.post("/staff/line/" + path, base_url=self.origin, data=data,
                             headers={"Origin": origin or self.origin})

    def open_confirmation(self):
        returned = self.tab.get(self.callback, base_url=self.origin, query_string=self.data)
        self.assertIn('id="resume"', returned.text)
        page = self.post("complete", self.data)
        self.assertIn('name="pin"', page.text)
        self.assertNotIn("012345</strong>", page.text)
        self.provider.assert_not_called()
        self.database.assert_not_called()

    def test_isolated_return_consumes_confirmation_and_sets_staff_session(self):
        self.open_confirmation()
        form = dict(self.data, pin="012345")
        response = self.post("confirm", form)
        self.assertEqual(response.location, "/staff")
        self.assertIn(login.DESK_COOKIE, response.headers["Set-Cookie"])
        self.assertEqual(self.post("confirm", form).status_code, 400)
        self.assertEqual(self.provider.call_count, 2)
        self.database.assert_called_once()

    def test_wrong_pin_cannot_use_a_valid_line_identity(self):
        self.open_confirmation()
        response = self.post("confirm", dict(self.data, pin="012346"))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.provider.call_count, 2)
        self.database.assert_not_called()

    def test_valid_pin_requires_existing_staff_access(self):
        self.open_confirmation()
        db = self.database.return_value.__enter__.return_value
        db.execute.return_value.fetchone.return_value = None
        response = self.post("confirm", dict(self.data, pin="012345"))
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(login.DESK_COOKIE, str(response.headers))

    def test_expired_swapped_or_cross_origin_return_fails_before_exchange(self):
        self.open_confirmation()
        form = dict(self.data, pin="012345")
        self.assertEqual(self.post("confirm", form, "https://other.example").status_code, 403)
        self.assertEqual(self.post("confirm", dict(form, code="swapped")).status_code, 400)
        self.assertEqual(self.post("confirm", dict(form, state=form["state"][:-2])).status_code, 400)
        expired = int(time()) + login.FLOW_LIFETIME + 1
        with patch.object(TimestampSigner, "get_timestamp", return_value=expired):
            self.assertEqual(self.post("confirm", form).status_code, 400)
        self.provider.assert_not_called()
        self.database.assert_not_called()
