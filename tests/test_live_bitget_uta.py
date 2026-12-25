"""Synthetic UTA contracts only; these fixtures are not exchange captures."""
import base64
import copy
import hashlib
import hmac
import os
import unittest
from unittest.mock import patch

from live_mock import ROOT, MARKERS, MockExchange
from kit import gate
from kit.live.bitget_uta import API, BitgetUTA
from kit.live.common import Order, VenueError, broker_id
from kit.live.config import number as D
from kit.live.http import HOSTS, Transport
from kit.live.keys import load


class BitgetUTATests(unittest.TestCase):
    def setUp(self):
        self.ex = MockExchange("bitget_uta")
        self.cfg, self.v = self.ex.bind(ROOT / "tests" / "unused")
        blocked = patch("socket.create_connection", side_effect=AssertionError("offline test attempted a connection"))
        blocked.start()
        self.addCleanup(blocked.stop)

    def order(self, price=None, reduce=False, side="BUY", quantity="1"):
        return Order("ETHUSDT", side, D(quantity), reduce, 1 if reduce else 3, "R" if reduce else "N",
                     D(100), D(price) if price else None, "KUTA123")

    def change_reply(self, suffix, change):
        original = self.ex.route
        def route(method, path, params):
            reply = original(method, path, params)
            return change(copy.deepcopy(reply)) if path.endswith(suffix) else reply
        return patch.object(self.ex, "route", side_effect=route)

    def test_hmac_headers_and_channel_only_on_private_post(self):
        self.v.tag = "TestUTAChannel"
        for private in (False, True):
            for method in ("GET", "POST"):
                body, headers, query = self.v.sign(method, "/api/v3/trade/place-order", {"symbol": "ETHUSDT"}, private)
                self.assertEqual(headers.get("X-CHANNEL-API-CODE"), self.v.tag if private and method == "POST" else None)
                self.assertEqual("ACCESS-KEY" in headers, private)
                if private:
                    message = (headers["ACCESS-TIMESTAMP"] + method + "/api/v3/trade/place-order" +
                               ("?" + query if query else "") + body)
                    expected = base64.b64encode(hmac.new(MARKERS[1].encode(), message.encode(), hashlib.sha256).digest()).decode()
                    self.assertEqual(headers["ACCESS-SIGN"], expected)
                    self.assertEqual(headers["ACCESS-KEY"], MARKERS[0])
                    self.assertEqual(headers["ACCESS-PASSPHRASE"], MARKERS[2])
        self.assertEqual(broker_id("bitget_uta", True, {"bitget_uta": self.v.tag}), self.v.tag)
        self.assertEqual(broker_id("bitget_uta", False, {"bitget_uta": self.v.tag}), "")

    def test_demo_header_contract_and_existing_transport_refusal(self):
        self.assertEqual(HOSTS["bitget_uta"], {"production": ("api.bitget.com",), "demo": ("api.bitget.com",)})
        with self.assertRaisesRegex(ValueError, "Bitget demo disabled"):
            Transport("bitget_uta", "demo", send=lambda *args: self.fail("must refuse before transport"))
        # Wire formatting is tested directly; the transport's demo safety rail stays closed.
        demo = BitgetUTA(self.v.http, self.v.credentials, demo=True)
        self.assertFalse(demo.production)
        for private in (False, True):
            for method in ("GET", "POST"):
                self.assertEqual(demo.sign(method, "/api/v3/public/time", {}, private)[1]["paptrading"], "1")
        self.assertNotIn("paptrading", self.v.sign("GET", "/api/v3/public/time", {}, False)[1])

    def test_production_verify_demo_credentials_require_passphrase_and_do_not_mix(self):
        for mode, prefix in (("production", "KIT_BITGET_UTA_API"), ("verify", "KIT_BITGET_UTA_VERIFY_API"),
                             ("demo", "KIT_BITGET_UTA_DEMO_API")):
            values = {prefix + k: v for k, v in zip(("_KEY", "_SECRET", "_PASSPHRASE"), MARKERS)}
            with patch.dict(os.environ, values, clear=True):
                c = load("bitget_uta", ROOT / "tests" / "unused", environment=mode)
                self.assertEqual((c.identity, c.signing, c.phrase), MARKERS)
                for missing in values:
                    with patch.dict(os.environ, {k: v for k, v in values.items() if k != missing}, clear=True):
                        with self.assertRaisesRegex(ValueError, "missing venue credentials"):
                            load("bitget_uta", ROOT / "tests" / "unused", environment=mode)
            with patch.dict(os.environ, values, clear=True):
                for other in ({"production", "verify", "demo"} - {mode}):
                    with self.assertRaises(ValueError):
                        load("bitget_uta", ROOT / "tests" / "unused", environment=other)

    def test_instrument_precision_minimums_and_marks(self):
        i = self.v.instruments()["BTCUSDT"]
        self.assertEqual((i.step, i.minimum, i.maximum, i.tick, i.min_notional),
                         (D("0.001"), D("0.001"), D(100), D("0.01"), D(5)))
        self.assertEqual(self.v.marks()["BTCUSDT"], D(100))
        for request in self.ex.requests:
            self.assertIn("category=USDT-FUTURES", request["query"])
            self.assertTrue(request["path"].startswith("/api/v3/"))

    def test_instruments_fail_closed_for_each_missing_field(self):
        for field in API["instruments"]["fields"]:
            with self.subTest(field=field), self.change_reply("/instruments", lambda rows: [{k: v for k, v in rows[0].items() if k != field}]):
                with self.assertRaises(ValueError):
                    self.v.instruments()

    def test_marks_and_time_fail_closed(self):
        for field in ("symbol", "markPrice"):
            with self.change_reply("/tickers", lambda rows: [{k: v for k, v in rows[0].items() if k != field}]):
                with self.assertRaises(ValueError):
                    self.v.marks()
        for reply in ({}, {"serverTime": "NaN"}, {"serverTime": "0"}, {"serverTime": "1.5"}):
            with self.change_reply("/time", lambda r: reply), self.assertRaises(ValueError):
                self.v.server_time_ms()

    def test_missing_envelope_and_wrong_success_code_refuse(self):
        for response in ({"data": []}, {"code": "00000"}, {"code": "00000", "data": None}):
            with patch.object(self.v.http, "send", return_value=(200, {}, response)), self.assertRaises(ValueError):
                self.v.instruments()
        with patch.object(self.v.http, "send", return_value=(200, {}, {"code": "40085", "data": {}})):
            with self.assertRaises(VenueError) as caught:
                self.v.instruments()
            self.assertEqual(caught.exception.code, "40085")

    def test_account_signed_positions_and_counted_orders(self):
        self.ex.positions = {"BTCUSDT": D("0.2"), "ETHUSDT": D("-0.3")}
        self.ex.orders, self.ex.conditional = {"XRPUSDT"}, {"SOLUSDT"}
        account = self.v.account()
        self.assertEqual(account.equity, D(1000))
        self.assertEqual(account.positions, self.ex.positions)
        self.assertEqual(account.counted(), {"BTCUSDT", "ETHUSDT", "XRPUSDT", "SOLUSDT"})
        self.assertTrue(account.one_way and account.supported)
        self.assertIsNone(account.withdraw)
        self.assertTrue(all(r["headers"]["ACCESS-KEY"] == MARKERS[0] for r in self.ex.requests))

    def test_modes_rejected_even_for_empty_account(self):
        self.ex.one_way = False
        self.assertFalse(self.v.account().one_way)
        self.ex.one_way, self.ex.supported = True, False
        self.assertFalse(self.v.account().supported)
        self.ex.supported = True
        with self.change_reply("/assets", lambda r: dict(r, assetList=[dict(coin="BTC", equity="1")])):
            self.assertFalse(self.v.account().supported)

    def test_account_fail_closed_for_all_missing_fields(self):
        self.ex.positions = {"ETHUSDT": D(1)}
        self.ex.orders = self.ex.conditional = {"BTCUSDT"}
        for name in ("settings", "assets", "positions", "orders", "conditional"):
            for field in API[name]["fields"]:
                def remove(reply):
                    row = reply["list"][0] if "list" in reply else reply
                    del row[field]
                    return reply
                with self.subTest(name=name, field=field), self.change_reply("/" + API[name]["path"], remove):
                    with self.assertRaises(ValueError):
                        self.v.account()
        with self.change_reply("/assets", lambda r: dict(r, assetList=[dict(coin="USDT")])):
            with self.assertRaises(ValueError):
                self.v.account()

    def test_position_side_and_duplicate_or_negative_quantity_refuse(self):
        self.ex.positions = {"ETHUSDT": D(1)}
        for field, value in (("holdSide", "unknown"), ("total", "-1"), ("total", "NaN")):
            def change(r):
                r["list"][0][field] = value
                return r
            with self.change_reply("/current-position", change), self.assertRaises(ValueError):
                self.v.account()
        with self.change_reply("/current-position", lambda r: dict(r, list=r["list"] * 2)), self.assertRaises(ValueError):
            self.v.account()

    def test_pagination_requires_cursor_and_detects_incomplete_or_repeated_pages(self):
        for name in ("positions", "orders", "conditional"):
            with self.subTest(name=name), self.change_reply("/" + API[name]["path"], lambda r: {"list": []}):
                with self.assertRaises(ValueError):
                    self.v.account()
        rows = [dict(symbol="ETHUSDT")] * 100
        for end in ("", "same"):
            with self.change_reply("/unfilled-orders", lambda r: dict(list=rows, endId=end)):
                with self.assertRaisesRegex(ValueError, "pagination incomplete"):
                    self.v.account()
        calls = []
        def pages(name, params, private):
            calls.append(params)
            return dict(list=[dict(symbol="BTCUSDT")], endId="next") if len(calls) == 1 else dict(list=[], endId="")
        with patch.object(self.v, "call", side_effect=pages):
            self.assertEqual(self.v.paged("orders"), [dict(symbol="BTCUSDT")])
        self.assertEqual(calls, [{"limit": 100}, {"limit": 100, "idLessThan": "next"}])

    def test_market_ioc_and_reduce_only_wire_contract(self):
        market = self.v.parameters(self.order())
        self.assertEqual(market, dict(category="USDT-FUTURES", symbol="ETHUSDT", qty="1", side="buy",
                                      orderType="market", reduceOnly="no", clientOid="KUTA123"))
        close = self.v.parameters(self.order("99.5", True, "SELL"))
        self.assertEqual(close, dict(category="USDT-FUTURES", symbol="ETHUSDT", qty="1", side="sell",
                                    orderType="limit", reduceOnly="yes", clientOid="KUTA123", price="99.5", timeInForce="ioc"))
        self.ex.positions = {"ETHUSDT": D("0.5")}
        self.assertEqual(self.v.place(self.order(reduce=True, side="SELL")).quantity, D("0.5"))
        self.assertEqual(self.ex.positions["ETHUSDT"], D(0))
        self.assertEqual(self.ex.requests[0]["path"], "/api/v3/trade/place-order")
        self.assertTrue(all(r["path"] == "/api/v3/trade/order-info" for r in self.ex.requests[1:]))

    def test_order_lookup_requires_identity_and_every_fill_field(self):
        self.ex.fills["KUTA123"] = ("filled", D(1), D(100))
        for field in API["lookup"]["fields"]:
            with self.subTest(field=field), self.change_reply("/order-info", lambda r: {k: v for k, v in r.items() if k != field}):
                with self.assertRaises(ValueError):
                    self.v.lookup("ETHUSDT", "KUTA123")
        with self.change_reply("/order-info", lambda r: dict(r, clientOid="OTHER")), self.assertRaises(ValueError):
            self.v.lookup("ETHUSDT", "KUTA123")
        self.ex.fills["KUTA123"] = ("canceled", D("0.5"), D(100))
        self.assertEqual(self.v.lookup("ETHUSDT", "KUTA123").state, "partial")
        self.assertIsNone(self.v.lookup("ETHUSDT", "ABSENT"))

    def test_paper_funding_refuses_unverified_settlement(self):
        self.assertEqual(self.v.funding([], 0, 1000), [])
        with self.assertRaisesRegex(ValueError, "funding settlement is unverified"):
            self.v.funding(["ETHUSDT"], 0, 1000)
        self.assertFalse(self.ex.requests)

    def test_malformed_post_acknowledgement_is_an_uncertain_outcome(self):
        for reply in ({}, {"orderId": "1"}, {"orderId": "1", "clientOid": "OTHER"}):
            self.ex.fills.clear()
            with self.change_reply("/place-order", lambda r: reply):
                with self.assertRaises(VenueError) as caught:
                    self.v.place(self.order())
                self.assertEqual(caught.exception.code, "transport")
                self.assertEqual(caught.exception.status, 200)
                self.assertEqual(self.v.lookup("ETHUSDT", "KUTA123").quantity, D(1))

    def test_gate_uid_with_optional_parent_uses_v3_only(self):
        for parent in (None, "12345"):
            requests = []
            def send(method, host, path, query, body, headers):
                requests.append((method, path, headers))
                data = dict(serverTime=str(int(self.ex.t * 1000))) if path.endswith("/time") else dict(userId="98765")
                if parent is not None and path.endswith("/info"):
                    data["parentId"] = parent
                return 200, {}, dict(code="00000", data=data)
            http = Transport("bitget_uta", send=send, now=lambda: self.ex.t, sleep=lambda _: None)
            self.assertEqual(gate.own_uid("bitget_uta", self.v.credentials, http), ("98765", parent))
            self.assertEqual([(m, p) for m, p, h in requests], [("GET", "/api/v3/public/time"), ("GET", "/api/v3/account/info")])
            self.assertNotIn("ACCESS-KEY", requests[0][2])
            self.assertEqual(requests[1][2]["ACCESS-PASSPHRASE"], MARKERS[2])
        with patch.object(self.v.http, "send", return_value=(200, {}, dict(code="00000", data={}))), patch.object(self.v.http, "sync"):
            with self.assertRaises(gate.VerificationError):
                gate.own_uid("bitget_uta", self.v.credentials, self.v.http)


def main():
    result = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromTestCase(BitgetUTATests))
    print("Bitget UTA offline: %d tests, %d failures, %d errors" %
          (result.testsRun, len(result.failures), len(result.errors)))
    assert result.wasSuccessful(), "Bitget UTA offline suite failed"


if __name__ == "__main__":
    main()
