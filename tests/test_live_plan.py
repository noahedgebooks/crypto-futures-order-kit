"""Pure sizing, minimums, cap trimming, mapping and phase contracts."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from live_mock import ROOT, MockExchange
from kit.live.common import Account, Instrument
from kit.live.config import Settings, VENUES, number as D
from kit.live import plan


class PlanTests(unittest.TestCase):
    def test_phase_order_and_flip(self):
        for venue in VENUES:
            with self.subTest(venue=venue), tempfile.TemporaryDirectory() as tmp:
                ex = MockExchange(venue)
                cfg, v = ex.bind(tmp)
                i, m = v.instruments(), v.marks()
                a, b, c = (ex.symbol(x) for x in ("ETH", "SOL", "ADA"))
                account = Account(D(1000), {a:D(2), b:D(1)})
                p = plan.build({a:D("-0.1"), b:D("0.15"), c:D("0.1")}, account, i, m, cfg)
                self.assertEqual([o.phase for o in p["orders"]], [1, 2, 3, 3])
                self.assertTrue(p["orders"][0].reduce_only)
                self.assertEqual(p["orders"][0].quantity, D(2))
                self.assertIn("O", [o.purpose for o in p["orders"]])

    def test_decimal_split_minimum_and_reduce_exemption(self):
        for venue in VENUES:
            with self.subTest(venue=venue), tempfile.TemporaryDirectory() as tmp:
                ex = MockExchange(venue)
                cfg, v = ex.bind(tmp, max_order_usdt=D(1000))
                i, m = v.instruments(), v.marks()
                s = ex.symbol("ETH")
                i[s].maximum = D("0.3")
                p = plan.build({s:D("0.10399")}, Account(D(1000)), i, m, cfg)
                self.assertEqual(sum(o.quantity for o in p["orders"]), D("1.039") if venue != "okx_swap" else D("1.03"))
                self.assertTrue(all(o.quantity <= D("0.3") for o in p["orders"]))
                i[s].min_notional = D(0 if venue == "okx_swap" else 5)
                p = plan.build({}, Account(D(1000), {s:D("0.02")}), i, m, cfg)
                self.assertEqual(bool(p["orders"]), venue in ("binance_um", "okx_swap"))  # OKX has no venue notional minimum.
                p = plan.build({s:D("0.0001")}, Account(D(1000)), i, m, cfg)
                self.assertFalse(p["orders"])

    def test_contract_capital_gross_and_clip(self):
        ex = MockExchange("okx_swap")
        cfg, v = ex.bind(ROOT / "tests" / "unused", capital_usdt=D(500), max_gross_usdt=D(100), max_order_usdt=D(40))
        i, m = v.instruments(), v.marks()
        s = ex.symbol("BTC")
        p = plan.build({"BTCUSDT":D("0.5")}, Account(D(1000)), i, m, cfg)
        self.assertEqual(p["scale"], D("0.4"))
        self.assertEqual(p["targets"][s], D(100))
        self.assertEqual(p["orders"][0].quantity, D(40))
        self.assertEqual(p["gross_after"], D(100))
        with self.assertRaises(ValueError):
            plan.build({s:101}, Account(D(1000)), i, m, cfg)
        for w in (float("nan"), float("inf"), True):
            with self.assertRaises(ValueError):
                plan.build({s:w}, Account(D(1000)), i, m, cfg)

    def test_equity_never_raised_by_capital(self):
        ex = MockExchange("binance_um")
        cfg, v = ex.bind(ROOT / "tests" / "unused", capital_usdt=D(5000))
        p = plan.build({"ETHUSDT":D("0.1")}, Account(D(100)), v.instruments(), v.marks(), cfg)
        self.assertEqual(p["gross_before"], D(10))

    def test_ioc_tick_directions_and_bands(self):
        i = Instrument("SS", "S", D("0.01"), D("0.01"), D(10), D("0.03"), buy_limit=D("100.43"), sell_limit=D("99.57"))
        self.assertEqual(plan.limit_price(D(100), "BUY", i, D(50)), D("100.41"))
        self.assertEqual(plan.limit_price(D(100), "SELL", i, D(50)), D("99.57"))
        i.buy_limit = None
        with self.assertRaises(ValueError):
            plan.limit_price(D(100), "BUY", i, D(50))

    def test_trim_largest_and_optional_rescale(self):
        ex = MockExchange("binance_um")
        cfg, v = ex.bind(ROOT / "tests" / "unused", max_symbols=1, max_order_usdt=D(1000))
        i, m = v.instruments(), v.marks()
        a = Account(D(1000))
        p = plan.build({"ETHUSDT":D("0.2"), "SOLUSDT":D("0.3")}, a, i, m, cfg)
        self.assertEqual(p["targets"]["SOLUSDT"], D(3))
        self.assertNotIn("ETHUSDT", p["targets"])
        cfg.cap_rescale = True
        p = plan.build({"ETHUSDT":D("0.2"), "SOLUSDT":D("0.3")}, a, i, m, cfg)
        self.assertEqual(p["targets"]["SOLUSDT"], D(5))

    def test_mapping_multiplier_exclusions_and_open_orders(self):
        ex = MockExchange("okx_swap")
        cfg, v = ex.bind(ROOT / "tests" / "unused", exclude_symbols=("BTCUSDT",))
        i, m = v.instruments(), v.marks()
        btc, mult, eth = ex.symbol("BTC"), ex.symbol("1000PEPE"), ex.symbol("ETH")
        a = Account(D(1000), {btc:D(10), eth:D(1)}, {eth})
        with self.assertRaises(ValueError):
            plan.build({"1000PEPEUSDT":D("0.1")}, a, i, m, cfg)
        cfg.symbol_map["1000PEPEUSDT"] = mult
        p = plan.build({"1000PEPEUSDT":D("0.1")}, a, i, m, cfg)
        self.assertEqual([o.symbol for o in p["orders"]], [mult])

    def test_client_ids(self):
        cut = datetime(2026, 11, 2, tzinfo=timezone.utc)
        a = plan.client_id(cut, 1, "BTCUSDT", "N", 0)
        self.assertEqual(len(a), 21)
        self.assertTrue(a.isalnum())
        self.assertEqual(a, plan.client_id(cut, 1, "BTCUSDT", "N", 0))
        self.assertNotEqual(a, plan.client_id(cut, 2, "BTCUSDT", "N", 0))
        self.assertNotEqual(a, plan.client_id(cut, 1, "BTCUSDT", "N", 1))
        with self.assertRaises(ValueError):
            plan.client_id(cut, 36, "BTCUSDT", "N", 0)
