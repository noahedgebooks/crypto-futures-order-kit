"""Signing preimages, parsers, pacing and explicit unverified band refusals."""
import unittest
from unittest.mock import patch
from urllib.parse import parse_qsl, urlencode
from live_mock import ROOT, MockExchange, MARKERS
from kit.live.config import VENUES, number as D
from kit.live.common import Order, VenueError, checked
from kit.live.http import Transport


class VenueTests(unittest.TestCase):
    def test_okx_ioc_bands_from_public_endpoint(self):
        ex = MockExchange("okx_swap")
        cfg, v = ex.bind(ROOT / "tests" / "unused", order_type="ioc")
        i = v.instruments()["BTC-USDT-SWAP"]
        self.assertEqual((i.buy_limit, i.sell_limit), (D(103), D(97)))
        self.assertTrue(any(r["path"].endswith("/price-limit") for r in ex.requests))

    def test_demo_destinations_and_headers(self):
        for venue in VENUES:
            ex = MockExchange(venue)
            if venue in ("bitget_usdtm", "bitget_uta"):
                with self.assertRaisesRegex(ValueError, "Bitget demo disabled"):
                    ex.bind(ROOT / "tests" / "unused", environment="demo")
                continue
            cfg, v = ex.bind(ROOT / "tests" / "unused", environment="demo")
            v.server_time_ms()
            r = ex.requests[-1]
            from kit.live.http import HOSTS
            self.assertEqual(r["host"], HOSTS[venue]["demo"][0])
            if venue == "okx_swap":
                self.assertEqual(r["headers"]["x-simulated-trading"], "1")
            if venue in ("bitget_usdtm", "bitget_uta"):
                self.assertEqual(r["headers"]["paptrading"], "1")

    def test_mock_ioc_fill_and_expiry(self):
        for venue in VENUES:
            with self.subTest(venue=venue):
                ex = MockExchange(venue)
                cfg, v = ex.bind(ROOT / "tests" / "unused")
                o = Order(ex.symbol("ETH"), "BUY", D(1), False, 3, "N", D(100), D(99), "KIOC1")
                self.assertEqual(v.place(o).quantity, D(0))
                self.assertFalse(ex.positions[o.symbol])
                o.price, o.client_id = D(101), "KIOC2"
                self.assertEqual(v.place(o).quantity, D(1))

    def test_signing_preimages_and_corrected_timestamps(self):
        for venue in VENUES:
            with self.subTest(venue=venue):
                ex = MockExchange(venue)
                cfg, v = ex.bind(ROOT / "tests" / "unused")
                v.http.offset_ms = 490
                stamp = str(int(ex.t * 1000 + 490))
                captured = []
                def signing(key, message, encoded=False):
                    self.assertEqual(key, MARKERS[1])
                    captured.append(message)
                    return "fake-signature"
                with patch("kit.live." + venue + ".digest", side_effect=signing):
                    for method in ("GET", "POST"):
                        path = "/order"
                        body, headers, query = v.sign(method, path, dict(symbol="BTCUSDT", quantity="1"), True)
                        if venue == "binance_um":
                            self.assertEqual(dict(parse_qsl(query))["timestamp"], stamp)
                            expected = query.split("&signature=")[0]
                        elif venue == "bybit_linear":
                            self.assertEqual(headers["X-BAPI-TIMESTAMP"], stamp)
                            expected = stamp + MARKERS[0] + "5000" + (query if method == "GET" else body)
                        else:
                            ts = next(value for key, value in headers.items() if key.endswith("TIMESTAMP"))
                            expected = ts + method + path + ("?" + query if query else "") + body
                        self.assertEqual(captured[-1], expected)

    def test_instrument_parsers_and_restrictions(self):
        for venue in VENUES:
            with self.subTest(venue=venue):
                ex = MockExchange(venue)
                cfg, v = ex.bind(ROOT / "tests" / "unused")
                info = v.instruments()
                self.assertEqual(len(info), 15)
                self.assertTrue(info[ex.symbol("BTC")].managed)
                self.assertEqual(info[ex.symbol("BTC")].contract, D("0.01") if venue == "okx_swap" else D(1))
                for base in ("INDEX", "STOCK", "PRE", "USDC"):
                    self.assertFalse(info[ex.symbol(base)].managed)
                for base in ("HALT", "DEL", "RISK"):
                    self.assertFalse(info[ex.symbol(base)].opening)
                self.assertEqual(info[ex.symbol("BTC")].reduce_exempt, venue == "binance_um")

    def test_all_ioc_wire_formats(self):
        for venue in VENUES:
            with self.subTest(venue=venue):
                ex = MockExchange(venue)
                cfg, v = ex.bind(ROOT / "tests" / "unused")
                o = Order(ex.symbol("ETH"), "BUY", D(1), False, 3, "N", D(100), D("100.5"), "K12345")
                p = v.parameters(o)
                self.assertEqual(p.get("timeInForce", p.get("force", p.get("ordType"))), "ioc" if venue in ("okx_swap", "bitget_usdtm", "bitget_uta") else "IOC")
                if venue == "binance_um":
                    self.assertEqual(p["selfTradePreventionMode"], "EXPIRE_TAKER")
                if venue in ("okx_swap", "bitget_usdtm"):
                    self.assertEqual(p.get("tdMode", p.get("marginMode")), "cross" if venue == "okx_swap" else "crossed")

    def test_unverified_ioc_bands_fail_closed(self):
        from kit.live.plan import build
        from kit.live.common import Account
        for venue in ("bybit_linear", "bitget_usdtm", "bitget_uta"):
            ex = MockExchange(venue)
            cfg, v = ex.bind(ROOT / "tests" / "unused", order_type="ioc")
            with self.assertRaises(ValueError):
                build({"ETHUSDT":D("0.1")}, Account(D(1000)), v.instruments(), v.marks(), cfg)

    def test_bybit_lookup_finds_a_cancelled_order_that_history_hides_by_default(self):
        ex = MockExchange("bybit_linear")
        cfg, v = ex.bind(ROOT / "tests" / "unused")
        row, asked = dict(orderStatus="Cancelled", cumExecQty="0", avgPrice=""), []

        def get(path, params=None, private=False):
            asked.append((path, params.get("orderStatus")))
            return dict(list=[row] if "Cancelled" in (params.get("orderStatus") or "") else [])
        v.get = get
        fill = v.lookup("BTCUSDT", "kitx")
        self.assertEqual((fill.state, fill.quantity), ("canceled", D(0)))
        self.assertEqual(asked, [("order/realtime", None), ("order/history", None),
                                 ("order/history", "Cancelled,Rejected,Deactivated")])
        v.get = lambda *a, **k: dict(list=[])
        self.assertIsNone(v.lookup("BTCUSDT", "kitx"))  # absent everywhere stays "unknown", never "not placed"

    def test_five_requests_per_second_and_usage_headers(self):
        for venue, headers in (("binance_um", {"X-MBX-USED-WEIGHT-1M":"1921"}),
                               ("bybit_linear", {"X-Bapi-Limit":"10", "X-Bapi-Limit-Status":"1"})):
            ex = MockExchange(venue)
            cfg, v = ex.bind(ROOT / "tests" / "unused")
            first = ex.t
            v.server_time_ms()
            v.server_time_ms()
            self.assertGreaterEqual(ex.t - first + 1e-6, 0.2)
            if venue == "bybit_linear":
                headers["X-Bapi-Limit-Reset-Timestamp"] = str(int(ex.t * 1000 + 1500))
            ex.headers = headers
            v.server_time_ms()
            at = ex.t
            v.server_time_ms()
            self.assertGreaterEqual(ex.t - at, 1.29 if venue == "bybit_linear" else 59.9)

    def test_clock_roundtrip_retries_three_times(self):
        ex = MockExchange("binance_um")
        cfg, v = ex.bind(ROOT / "tests" / "unused")
        original = ex.send
        def slow(*a):
            ex.sleep(1.1)
            return original(*a)
        v.http.send = slow
        with self.assertRaises(ValueError):
            v.http.sync(v)
        self.assertEqual(len(ex.requests), 3)

    def test_http_status_codes_and_redirects_never_followed(self):
        for status, code in ((400, -1021), (429, 0), (418, 0), (503, 0), (302, 0)):
            http = Transport("binance_um", send=lambda *a: (status, {"Retry-After":"99"}, {"code":code}))
            with self.assertRaises(VenueError) as caught:
                http.request("GET", http.host, "/time")
            self.assertEqual(caught.exception.status, status)
            self.assertEqual(caught.exception.retry_after, 60)

    def test_application_error_code_is_safe(self):
        for code in ("10002", MARKERS[0]):
            with self.assertRaises(VenueError) as caught:
                checked({"code":code})
            self.assertNotIn(MARKERS[0], str(caught.exception))
