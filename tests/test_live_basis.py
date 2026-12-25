"""Offline tests for the built-in Basis strategy (Binance USD-M). Fake accounts only; sockets are banned by the suite."""
import contextlib
import hashlib
import io
import json
import re
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch
from live_mock import ROOT, CUT, MockExchange, live_engine, target
from kit.live import basis, run
from kit.live.common import VenueError
from kit.live.config import Settings, number as D
from kit.live.engine import Engine, Stop

ZERO = D(0)
# Results of ours never go into a public file. Any signed percentage counts, and any percentage or basis points in the same
# sentence as a result word. The rule knows no list of old numbers.
NUMBER = r"(?<![\w.])\d+(?:[.,]\d+)*\s?(?:%|bps?\b|basis points?\b)"
RESULT = (r"\b(?:returns?|returned|profits?|earned|earns?|gain(?:s|ed)?|yield(?:s|ed)?|shar[p]e|drawdowns?|back-?test\w*|median|"
          r"win rate|per year|a year|annuali[sz]ed|APR|APY|CAGR)\b")
PERFORMANCE = re.compile(r"(?<![\w.)}\]])[+\u2212-]\d+(?:[.,]\d+)*\s?%%(?!\w)|%s[^.\n]{0,80}?%s|%s[^.\n]{0,80}?%s|\bshar[p]e\b" %
                         (RESULT, NUMBER, NUMBER, RESULT), re.I)
REMOVED = re.compile(r"\b(?:data|panel|features|models|backtest|fresh|quickstart|run_textbook|live_targets_example|fetch_online|synth)"
                     r"\.py\b|\bkit\.(?:live\.)?(?:data|panel|features|models|backtest|fresh)\b|\bMETHODOLOGY\.md\b|"
                     r"\busdt_perps_\w+\.txt\b|\bbinance\.vision\b", re.I)


def public_texts():
    """Every text file of the public tree. This file's own rules and planted examples are written so that they do not match."""
    for path in sorted(ROOT.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            try:
                yield path.relative_to(ROOT).as_posix(), path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                pass  # icons


def hits(rule, name, text):
    return ["%s line %d: %s" % (name, n, m.group(0)) for n, line in enumerate(text.splitlines(), 1) for m in rule.finditer(line)]


class BasisExchange(MockExchange):
    """The Binance mock plus the endpoints Basis uses. Prices: BTC 20000, ETH 1000."""
    def __init__(self):
        super().__init__("binance_um")
        self.multi = True
        self.assets = {"BTC": D("0.1"), "ETH": D("1.5")}
        self.equity, self.maint, self.rate = D(3500), None, D("0.0001")  # maint None: 1% of the open short notional
        self.prices = {"BTCUSDT": D(20000), "ETHUSDT": D(1000)}
        self.income = []  # (time_ms, amount)

    def route(self, method, path, p):
        if path == "/fapi/v1/multiAssetsMargin":
            if method == "POST":
                self.multi = p["multiAssetsMargin"] == "true"
                return dict(code=200, msg="success")
            return dict(multiAssetsMargin=self.multi)
        if path == "/fapi/v3/account":
            maint = self.maint if self.maint is not None else sum(
                (abs(q) * self.prices[s] for s, q in self.positions.items() if s in self.prices), ZERO) / 100
            return dict(totalMarginBalance=str(self.equity), totalMaintMargin=str(maint),
                        portfolioMargin=not self.supported,
                        assets=[dict(asset=a, walletBalance=str(v)) for a, v in self.assets.items()])
        if path == "/fapi/v1/income":
            assert p["incomeType"] == "FUNDING_FEE"
            return [dict(income=str(v), time=t) for t, v in self.income if int(p["startTime"]) <= t <= int(p["endTime"])]
        if path == "/fapi/v1/premiumIndex" and "symbol" in p:
            return dict(symbol=p["symbol"], lastFundingRate=str(self.rate), markPrice=str(self.prices[p["symbol"]]))
        return super().route(method, path, p)

    def posts(self):
        return [r for r in self.requests if r["method"] == "POST"]

    def now_ms(self):
        return int(self.t * 1000)


class BasisTests(unittest.TestCase):
    def setUp(self):
        access = patch("kit.gate.verify", return_value="12345")
        access.start()
        self.addCleanup(access.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.output = io.StringIO()
        self.capture = contextlib.redirect_stdout(self.output)
        self.capture.__enter__()
        self.n = 0

    def tearDown(self):
        self.capture.__exit__(None, None, None)
        self.tmp.cleanup()

    def engine(self, ex, mode="live", again=None, **kw):
        if again is not None:  # a later run on the same state folder
            return Engine(again.cfg, again.venue, mode)
        self.n += 1
        kw.setdefault("max_gross_usdt", 10000)
        kw.setdefault("max_order_usdt", 1000)
        if mode == "demo":
            kw.update(environment="demo", refuse_withdraw_permission=False)
        cfg, v = ex.bind(self.root / ("s%d" % self.n), **kw)
        Path(cfg.state_dir).mkdir(parents=True, exist_ok=True)
        Path(cfg.state_dir, "LIVE_CONFIRM.txt").write_text(cfg.confirmation() + "\n")
        return Engine(cfg, v, mode)

    def refused(self, ex, pattern, mode="live", **kw):
        eng = self.engine(ex, mode, **kw)
        with self.assertRaisesRegex(Stop, pattern):
            basis.run(eng)
        self.assertEqual(ex.posts(), [], pattern)
        self.assertEqual(ex.placed, [], pattern)

    def instruments(self, ex):
        cfg, v = ex.bind(self.root / "inst")
        return cfg, v.instruments(), v.marks()

    # ---- R2 targets
    def test_target_rounding_and_minimums(self):
        ex = BasisExchange()
        _, ins, marks = self.instruments(ex)
        shorts, notes = basis.targets({"BTC": D("0.1239"), "ETH": D("0.0004")}, ins, marks)
        self.assertEqual(shorts, {"BTCUSDT": D("0.123"), "ETHUSDT": ZERO})
        self.assertEqual([n["reason"] for n in notes], ["too small to hedge"])
        # 0.0024 BTC is above the quantity minimum but below the 50 USDT minimum notional at 20000
        shorts, notes = basis.targets({"BTC": D("0.0024"), "ETH": D("2")}, ins, marks)
        self.assertEqual(shorts, {"BTCUSDT": ZERO, "ETHUSDT": D("2")})
        self.assertEqual(notes[0]["symbol"], "BTCUSDT")
        self.assertEqual(basis.targets({}, ins, marks)[0], {"BTCUSDT": ZERO, "ETHUSDT": ZERO})

    # ---- R1 preflight: every refusal, before any order
    def test_each_preflight_refusal_sends_nothing(self):
        def put(**kw):
            return lambda ex: ex.__dict__.update(kw)
        cases = [
            ("hedge", put(one_way=False), "hedge .two-way. position mode", {}),
            ("portfolio", put(supported=False), "portfolio margin", {}),
            ("withdraw", put(withdraw=True), "withdrawal permission", {}),
            ("no futures permission", put(futures=False), "does not allow futures", {}),
            ("other symbol", lambda ex: ex.positions.update(SOLUSDT=D("-1")), "other symbols .SOLUSDT", {}),
            ("open order", lambda ex: ex.orders.add("BTCUSDT"), "open orders exist .BTCUSDT", {}),
            ("conditional order", lambda ex: ex.conditional.add("DOGEUSDT"), "open orders exist .DOGEUSDT", {}),
            ("long", lambda ex: ex.positions.update(ETHUSDT=D("1")), "long BTCUSDT or ETHUSDT", {}),
            ("shorts without multi", lambda ex: (setattr(ex, "multi", False), ex.positions.update(BTCUSDT=D("-1"))),
             "one strategy per account", dict(allow_multi_assets_switch=True)),
            ("multi off, no permission", put(multi=False), "Multi-Assets Mode is off", {}),
            ("no coins", put(assets={"USDT": D(100)}), "holds no BTC or ETH", {}),
            ("dust only", put(assets={"BTC": D("0.0004")}), "holds no BTC or ETH", {}),
            ("symbol closed", lambda ex: ex.rows[0].update(status="BREAK"), "BTCUSDT is not open", {}),
            ("gross cap", lambda ex: None, "above max_gross_usdt", dict(max_gross_usdt=100)),
            ("order count cap", lambda ex: None, "above max_orders_per_run", dict(max_orders_per_run=1)),
            ("order size cap", lambda ex: None, "max_order_usdt is too small", dict(max_order_usdt=10)),
        ]
        for name, setup, pattern, kw in cases:
            with self.subTest(name):
                ex = BasisExchange()
                setup(ex)
                self.refused(ex, pattern, **kw)

    def test_dry_run_with_multi_assets_off_previews_the_plan_and_never_switches(self):
        for allow in (False, True):
            with self.subTest(allow=allow):
                ex = BasisExchange()
                ex.multi = False
                self.output.truncate(0)
                self.output.seek(0)
                basis.run(self.engine(ex, "dry", allow_multi_assets_switch=allow))
                text = self.output.getvalue()
                self.assertIn(basis.MODE_OFF_LINE, text)
                self.assertIn("Multi-Assets Mode is off. A Live or Demo run will switch it on first only if "
                              "'allow Multi-Assets switch' is on; otherwise it will refuse.", text)
                self.assertIn("dry run, would send: SELL market", text)
                self.assertIn("4 order(s) planned, none sent", text)
                self.assertEqual(ex.posts(), [])
                self.assertEqual(ex.placed, [])
                self.assertFalse(ex.multi)
        # with the mode on the line is absent
        ex = BasisExchange()
        self.output.truncate(0)
        self.output.seek(0)
        basis.run(self.engine(ex, "dry"))
        self.assertNotIn("Multi-Assets Mode is off", self.output.getvalue())

    def test_live_with_multi_assets_off_and_switch_not_allowed_still_refuses(self):
        for mode in ("live", "demo"):
            ex = BasisExchange()
            ex.multi = False
            self.refused(ex, "Multi-Assets Mode is off", mode=mode)
            self.assertFalse(ex.multi)

    # ---- limits helper
    def test_minimum_limits_are_printed_in_the_dry_plan_and_in_refusals(self):
        # hedge 2000 + 1500 = 3500 USDT -> gross 5250 rounded up to 5300; orders of a fifth of the biggest leg
        # (400), 5 + 4 pieces plus one resend per coin = 11
        line = "max_gross_usdt >= 5300, max_order_usdt >= 400, max_orders_per_run >= 11"
        ex = BasisExchange()
        basis.run(self.engine(ex, "dry"))
        self.assertIn(line, self.output.getvalue())
        for kw in (dict(max_gross_usdt=100), dict(max_orders_per_run=1), dict(max_order_usdt=10)):
            with self.subTest(kw):
                ex = BasisExchange()
                eng = self.engine(ex, "live", **kw)
                with self.assertRaises(Stop) as caught:
                    basis.run(eng)
                self.assertIn(line, str(caught.exception))
                self.assertEqual(ex.posts(), [])
        # nothing is loosened: the settings are what the user saved
        self.assertEqual(eng.cfg.max_order_usdt, D(10))
        self.assertEqual(basis.round_up(D("5250")), D(5300))
        self.assertEqual(basis.round_up(D("1500")), D(1500))
        self.assertEqual(basis.round_up(D("12.1")), D(13))
        self.assertEqual(basis.round_up(D("0.2")), D(1))

    # ---- R1 mode switch permission
    def test_mode_switch_only_when_allowed_in_live_or_demo(self):
        for mode in ("live", "demo"):
            with self.subTest(mode):
                ex = BasisExchange()
                ex.multi = False
                self.refused(ex, "allow_multi_assets_switch", mode=mode)
                self.assertFalse(ex.multi)
                ex = BasisExchange()
                ex.multi = False
                eng = self.engine(ex, mode, allow_multi_assets_switch=True)
                basis.run(eng)
                self.assertTrue(ex.multi)
                posts = [r["path"] for r in ex.posts()]
                self.assertEqual(posts[0], "/fapi/v1/multiAssetsMargin")
                self.assertTrue(all(p == "/fapi/v1/order" for p in posts[1:]) and len(posts) > 1)
        self.assertIn(" allow_multi_assets_switch=on", Settings(allow_multi_assets_switch=True).confirmation())
        self.assertEqual(Settings().confirmation(), Settings(allow_multi_assets_switch=False).confirmation())
        self.assertNotIn("allow_multi_assets_switch", Settings().confirmation())

    # ---- R3 orders and R4 verify
    def test_run_hedges_wallet_with_market_sells_in_capped_chunks(self):
        ex = BasisExchange()
        basis.run(self.engine(ex))
        self.assertEqual(ex.positions, {"BTCUSDT": D("-0.100"), "ETHUSDT": D("-1.500")})
        orders = [p for p in ex.placed]
        self.assertTrue(all(p["side"] == "SELL" and p["type"] == "MARKET" and p["reduceOnly"] == "false" for p in orders))
        self.assertEqual(sorted((p["symbol"], D(p["quantity"])) for p in orders),
                         [("BTCUSDT", D("0.05")), ("BTCUSDT", D("0.05")), ("ETHUSDT", D("0.5")), ("ETHUSDT", D(1))])
        self.assertIn("hedge verified", self.output.getvalue())
        self.assertEqual(len({p["newClientOrderId"] for p in orders}), 4)

    def test_second_run_sends_nothing_and_a_smaller_wallet_reduces_only(self):
        ex = BasisExchange()
        basis.run(self.engine(ex))
        count = len(ex.placed)
        basis.run(self.engine(ex))
        self.assertEqual(len(ex.placed), count)
        ex.assets["BTC"] = D("0.04")
        basis.run(self.engine(ex))
        last = ex.placed[count:]
        self.assertEqual([(p["symbol"], p["side"], p["reduceOnly"], D(p["quantity"])) for p in last],
                         [("BTCUSDT", "BUY", "true", D("0.06"))])
        self.assertEqual(ex.positions["BTCUSDT"], D("-0.040"))

    def test_plan_sell_more_reduce_less_and_skip_under_one_step(self):
        ex = BasisExchange()
        cfg, ins, marks = self.instruments(ex)
        cfg = Settings(max_gross_usdt=10000, max_order_usdt=1000)
        shorts = {"BTCUSDT": D("0.1"), "ETHUSDT": ZERO}
        orders, _ = basis.plan_orders({"BTCUSDT": D("-0.05")}, shorts, ins, marks, cfg)
        self.assertEqual([(o.side, o.reduce_only, o.quantity, o.purpose) for o in orders], [("SELL", False, D("0.05"), "I")])
        orders, _ = basis.plan_orders({"BTCUSDT": D("-0.2")}, shorts, ins, marks, cfg)
        self.assertEqual([(o.side, o.reduce_only, o.quantity) for o in orders], [("BUY", True, D("0.1"))])
        orders, _ = basis.plan_orders({"BTCUSDT": D("-0.1004")}, shorts, ins, marks, cfg)
        self.assertEqual(orders, [])
        # 0.11 in 0.05 pieces leaves 0.01; every piece stays placeable and the sum is exact
        orders, _ = basis.plan_orders({}, {"BTCUSDT": D("0.11"), "ETHUSDT": ZERO}, ins, marks, cfg)
        self.assertEqual(sum(o.quantity for o in orders), D("0.11"))
        # a tiny remainder is merged into the previous piece instead of becoming an unplaceable order
        orders, _ = basis.plan_orders({}, {"BTCUSDT": D("0.1001"), "ETHUSDT": ZERO}, ins, marks, cfg)
        self.assertEqual(sum(o.quantity for o in orders), D("0.100"))
        # the same minimum notional guard: 0.002 BTC at 20000 is 40 USDT, below 50
        orders, notes = basis.plan_orders({}, {"BTCUSDT": D("0.002"), "ETHUSDT": ZERO}, ins, marks, cfg)
        self.assertEqual(orders, [])
        self.assertEqual(notes[0]["reason"], "difference below the exchange minimum order")

    def test_mismatch_after_orders_exits_once_without_retry(self):
        ex = BasisExchange()
        ex.faults = ["partial"] * 4
        eng = self.engine(ex)
        with self.assertRaisesRegex(Stop, "Basis hedge mismatch.*does not retry"):
            basis.run(eng)
        self.assertEqual(len(ex.placed), 4)
        self.assertEqual(len(ex.posts()), 4)
        self.assertIn("Basis report", self.output.getvalue())

    def test_mismatch_detection(self):
        ex = BasisExchange()
        _, ins, _ = self.instruments(ex)
        shorts = {"BTCUSDT": D("0.1"), "ETHUSDT": D("1.5")}
        self.assertEqual(basis.mismatches({"BTCUSDT": D("-0.1"), "ETHUSDT": D("-1.5")}, shorts, ins), {})
        self.assertEqual(basis.mismatches({"BTCUSDT": D("-0.1004"), "ETHUSDT": D("-1.5")}, shorts, ins), {})
        self.assertEqual(basis.mismatches({"BTCUSDT": D("-0.099"), "ETHUSDT": D("-1.5")}, shorts, ins),
                         {"BTCUSDT": D("0.001")})
        self.assertEqual(set(basis.mismatches({}, shorts, ins)), {"BTCUSDT", "ETHUSDT"})

    def test_dry_run_plans_and_sends_nothing(self):
        ex = BasisExchange()
        basis.run(self.engine(ex, "dry"))
        self.assertEqual(ex.posts(), [])
        self.assertIn("none sent", self.output.getvalue())
        self.assertIn("would send: SELL market 0.05 BTCUSDT", self.output.getvalue())

    # ---- R5 report
    def test_report_numbers_and_warnings(self):
        ex = BasisExchange()
        _, ins, marks = self.instruments(ex)
        wallet = dict(assets={"BTC": D("0.1"), "ETH": D("1.5")}, margin_balance=D(1000), maint_margin=D(299))
        shorts = {"BTCUSDT": D("0.1"), "ETHUSDT": D("1.5")}
        pos = {"BTCUSDT": D("-0.1"), "ETHUSDT": D("-1.5")}  # 3500 USDT of shorts
        rep = basis.report(wallet, pos, marks, shorts, ins, {7: D(2), 30: D(5)})
        self.assertEqual((rep["margin_ratio"], rep["exposure"]), ("0.2990", "3.50"))
        self.assertEqual(len(rep["warnings"]), 1)  # exposure only: 3.5 >= 2.5, ratio 29.9% < 30%
        self.assertIn("exposure", rep["warnings"][0])
        self.assertIn("close part of the shorts", rep["warnings"][0])
        self.assertIn("move part of the coins from the Futures wallet back to Spot", rep["warnings"][0])
        self.assertEqual(rep["info"], [])
        wallet.update(maint_margin=D(700), margin_balance=D(2000))  # ratio 35% warns; exposure 1.75 does not
        rep = basis.report(wallet, pos, marks, shorts, ins, {7: D("-0.5"), 30: None})
        self.assertEqual(len(rep["warnings"]), 1)
        self.assertIn("margin ratio", rep["warnings"][0])
        self.assertTrue(rep["info"] and rep["info"][0].startswith("INFO: funding was negative"))
        self.assertIsNone(rep["funding_30d"])

    def test_report_edge_cases(self):
        ex = BasisExchange()
        _, ins, marks = self.instruments(ex)
        shorts = {"BTCUSDT": D("0.1"), "ETHUSDT": ZERO}
        pos = {"BTCUSDT": D("-0.1")}
        rep = basis.report(dict(assets={}, margin_balance=D(100), maint_margin=D(30)), pos, marks, shorts, ins, {})
        self.assertTrue(any("margin ratio" in w for w in rep["warnings"]))  # exactly 30% warns
        rep = basis.report(dict(assets={}, margin_balance=D(800), maint_margin=D(1)), pos, marks, shorts, ins, {})
        self.assertTrue(any("exposure" in w for w in rep["warnings"]))  # exactly 2.5 warns
        rep = basis.report(dict(assets={}, margin_balance=D(801), maint_margin=D(1)), pos, marks, shorts, ins, {})
        self.assertEqual(rep["warnings"], [])

    def test_run_reports_funding_and_never_trades_to_fix_a_warning(self):
        ex = BasisExchange()
        now = ex.now_ms()
        ex.income = [(now - 86400000, D("1.5")), (now - 10 * 86400000, D("-2"))]
        ex.maint = D(1200)  # 34% of 3500: WARN
        basis.run(self.engine(ex))
        text = self.output.getvalue()
        self.assertIn("funding received: 7 days 1.5 | 30 days -0.5", text)
        self.assertIn("WARN: margin ratio", text)
        self.assertEqual(len(ex.placed), 4)  # the hedge only
        ex.income = [(now - 86400000, D("-1"))]
        self.output.truncate(0)
        self.output.seek(0)
        basis.run(self.engine(ex))
        self.assertIn("INFO: funding was negative", self.output.getvalue())
        self.assertEqual(len(ex.placed), 4)

    # ---- review fixes: rails, loss limit, minimum-order gap, report timing, crash recovery
    def test_gross_cap_never_blocks_reduce_only_orders_and_the_report_still_prints(self):
        ex = self.hedged()
        ex.assets["BTC"] = D("0.05")  # target 1000 + 1500 = 2500 USDT, above the cap; the BTC short is 0.05 too large
        basis.run(self.engine(ex, max_gross_usdt=2000))
        self.assertEqual([(p["side"], p["reduceOnly"], D(p["quantity"])) for p in ex.placed], [("BUY", "true", D("0.05"))])
        self.assertEqual(ex.positions["BTCUSDT"], D("-0.050"))
        self.assertIn("Basis report", self.output.getvalue())
        count = len(ex.placed)
        basis.run(self.engine(ex, max_gross_usdt=2000))  # nothing to do and still above the cap: no refusal
        self.assertEqual(len(ex.placed), count)
        ex = self.hedged()
        ex.assets["ETH"] = D(3)  # an opening order above the cap is still refused, and the report prints first
        self.output.truncate(0)
        self.output.seek(0)
        with self.assertRaisesRegex(Stop, "above max_gross_usdt"):
            basis.run(self.engine(ex, max_gross_usdt=2000))
        self.assertEqual(ex.placed, [])
        self.assertIn("Basis report", self.output.getvalue())

    def test_transfer_out_reduces_without_tripping_the_loss_limit_and_uses_its_own_reference(self):
        ex = BasisExchange()
        first = self.engine(ex)
        basis.run(first)
        self.assertEqual(first.state["basis_equity"], "3500")
        self.assertNotIn("equity", first.state)
        count = len(ex.placed)
        ex.assets["BTC"], ex.equity = D("0.07"), D(2450)  # 30% of the coins moved back to Spot
        second = self.engine(ex, again=first)
        basis.run(second)
        self.assertFalse(second.cfg.stop_file("live").exists())
        self.assertEqual([(p["side"], p["reduceOnly"], D(p["quantity"])) for p in ex.placed[count:]], [("BUY", "true", D("0.03"))])
        self.assertEqual(second.state["basis_equity"], "2450")
        # a run that must open shorts after an equity drop still stops, and --reset-loss-reference clears it
        ex.assets["ETH"], ex.equity = D(3), D(1500)
        with self.assertRaisesRegex(Stop, "daily loss limit"):
            basis.run(self.engine(ex, again=first))
        self.assertTrue(first.cfg.stop_file("live").exists())
        first.cfg.stop_file("live").unlink()
        basis.run(self.engine(ex, again=first), reset_loss_reference=True)
        self.assertEqual(ex.positions["ETHUSDT"], D("-3.000"))

    def test_targets_mode_equity_reference_is_left_alone(self):
        ex = BasisExchange()
        eng = self.engine(ex)
        Path(eng.state_path).write_text('{"equity": "123"}\n')
        basis.run(eng)
        self.assertEqual((eng.state["equity"], eng.state["basis_equity"]), ("123", "3500"))

    def test_increase_below_the_exchange_minimum_is_reported_not_a_mismatch(self):
        ex = BasisExchange()
        first = self.engine(ex)
        basis.run(first)
        count = len(ex.placed)
        ex.assets["BTC"] = D("0.102")  # +0.002 BTC = 40 USDT, below the 50 USDT minimum order
        for _ in range(2):
            self.output.truncate(0)
            self.output.seek(0)
            basis.run(self.engine(ex, again=first))
            self.assertEqual(len(ex.placed), count)
            self.assertIn("BTCUSDT gap 0.002 left: below the exchange minimum order", self.output.getvalue())
        ex.assets["ETH"], ex.faults = D("2.5"), ["partial"]  # a real fill gap on ETH is still a mismatch; BTC is not
        with self.assertRaisesRegex(Stop, "Basis hedge mismatch: ETHUSDT gap 0.50. Check"):
            basis.run(self.engine(ex, again=first))

    def test_report_after_orders_shows_the_new_maintenance_margin(self):
        ex = BasisExchange()
        basis.run(self.engine(ex))
        found = re.search(r"maintenance margin ([\d.]+)", self.output.getvalue())
        self.assertEqual(D(found.group(1)), D(35))  # 1% of 3500 USDT of shorts, read after the orders

    def test_pending_requires_resume_and_replans_from_positions(self):
        ex = BasisExchange()
        eng = self.engine(ex)
        Path(eng.state_path).write_text('{"pending": {"symbol": "BTCUSDT", "client_id": "abc123"}, "pending_contract": "1"}\n')
        with self.assertRaisesRegex(Stop, "pending order requires --resume"):
            basis.run(eng)
        self.assertEqual(ex.posts(), [])
        # the crashed order did fill: half of the BTC hedge is already open
        ex.positions["BTCUSDT"] = D("-0.05")
        ex.fills[eng.venue.wire_id("abc123")] = ("FILLED", D("0.05"), D(100))
        again = self.engine(ex, again=eng)
        basis.run(again, resume=True)
        self.assertNotIn("pending", again.state)
        self.assertEqual(sum(D(p["quantity"]) for p in ex.placed if p["symbol"] == "BTCUSDT"), D("0.05"))
        self.assertEqual(ex.positions, {"BTCUSDT": D("-0.100"), "ETHUSDT": D("-1.500")})

    # ---- R6 close hedge
    def hedged(self):
        ex = BasisExchange()
        ex.positions = {"BTCUSDT": D("-0.1"), "ETHUSDT": D("-1.5")}
        return ex

    def test_close_hedge_buys_back_reduce_only_and_leaves_coins(self):
        ex = self.hedged()
        basis.close(self.engine(ex))
        self.assertEqual({s: q for s, q in ex.positions.items() if q}, {})
        self.assertTrue(ex.placed and all(p["side"] == "BUY" and p["reduceOnly"] == "true" for p in ex.placed))
        self.assertTrue(ex.multi)  # no switch-off unless asked
        self.assertEqual(ex.assets, {"BTC": D("0.1"), "ETH": D("1.5")})

    def test_close_hedge_optionally_switches_the_mode_off_only_when_flat(self):
        ex = self.hedged()
        basis.close(self.engine(ex), switch_off=True)
        self.assertFalse(ex.multi)
        ex = self.hedged()
        ex.positions["SOLUSDT"] = D("-1")
        basis.close(self.engine(ex), switch_off=True)
        self.assertTrue(ex.multi)
        self.assertIn("Multi-Assets Mode left on", self.output.getvalue())
        self.assertEqual(ex.positions["SOLUSDT"], D("-1"))

    def test_close_hedge_shows_and_logs_the_code_when_the_switch_off_is_refused(self):
        ex = self.hedged()
        eng = self.engine(ex)
        attempts = []

        def refuse(on):
            attempts.append(on)
            raise VenueError(400, "-4168")
        eng.venue.set_multi_assets = refuse
        self.assertEqual(basis.close(eng, switch_off=True), dict(orders=eng.sent))
        self.assertEqual({s: q for s, q in ex.positions.items() if q}, {})
        self.assertTrue(ex.multi)
        self.assertEqual(attempts, [False])  # one try, no automatic retry
        self.assertIn("Multi-Assets Mode is still on: the exchange refused the switch (code -4168). The hedge is closed; run Close "
                      "hedge again or switch it off in the Binance futures settings.", self.output.getvalue())
        self.assertNotIn("switched off.", self.output.getvalue())
        events = [json.loads(line) for line in eng.log_path.read_text(encoding="utf-8").splitlines()]
        refused = [e for e in events if e["event"] == "multi_assets_switch_refused"]
        self.assertEqual([(e["status"], e["code"]) for e in refused], [(400, "-4168")])
        self.assertEqual(events[-1]["event"], "end")

    def test_close_hedge_dry_and_paper(self):
        ex = self.hedged()
        basis.close(self.engine(ex, "dry"), switch_off=True)
        self.assertEqual(ex.posts(), [])
        self.assertTrue(ex.multi)
        with self.assertRaisesRegex(Stop, "Paper has no hedge"):
            basis.close(types.SimpleNamespace(mode="paper"))

    # ---- R7 paper
    def test_paper_estimate_uses_public_data_and_typed_amounts(self):
        ex = BasisExchange()
        cfg, v = ex.bind(self.root / "paper", paper_btc=D("0.25"), paper_eth=D("2"))
        v.credentials = None
        basis.paper(v, cfg)
        text = self.output.getvalue()
        self.assertIn("SELL MARKET 0.25 BTCUSDT (about 5000.00 USDT)", text)
        self.assertIn("estimated 1.5000 USDT per day", text)  # 5000 * 0.0001 * 3
        self.assertIn("estimated 0.6000 USDT per day", text)  # 2000 * 0.0001 * 3
        self.assertIn("2.1000 USDT", text)
        self.assertIn("Not a simulation of results", text)
        self.assertFalse(any(r["headers"] for r in ex.requests))  # public requests only, no signing headers
        self.assertEqual(ex.posts(), [])
        with self.assertRaisesRegex(Stop, "enter virtual BTC and ETH amounts"):
            basis.paper(v, Settings())

    # ---- R9 one strategy per account
    def test_targets_mode_refused_on_a_multi_assets_account_with_basis_shorts(self):
        ex = BasisExchange()
        ex.positions = {"BTCUSDT": D("-0.1")}
        eng = live_engine(ex, self.root / "t1")
        with self.assertRaisesRegex(Stop, "One strategy per account"):
            eng.run(target({"ETHUSDT": D("0.01")}))
        self.assertEqual(ex.posts(), [])
        ex = BasisExchange()
        ex.positions = {"BTCUSDT": D("-0.1")}
        ex.multi = False
        eng = live_engine(ex, self.root / "t2")
        eng.run(target({"BTCUSDT": D("-0.001")}))  # Multi-Assets Mode is off: the conflict rule does not apply
        self.assertTrue(ex.posts())
        # a long BTC position does not trigger it (those are not Basis shorts) and costs no extra request
        ex = BasisExchange()
        ex.positions = {"BTCUSDT": D("0.1")}
        eng = live_engine(ex, self.root / "t3")
        eng.run(target({"BTCUSDT": D("0.001")}))
        self.assertNotIn("/fapi/v1/multiAssetsMargin", [r["path"] for r in ex.requests])

    def test_basis_refused_where_targets_positions_exist(self):
        ex = BasisExchange()
        ex.multi = False
        ex.positions = {"BTCUSDT": D("-0.1")}
        self.refused(ex, "one strategy per account", allow_multi_assets_switch=True)

    # ---- CLI
    def cli(self, *argv, venue="binance_um", strategy=None):
        ini = self.root / ("cli_%s.ini" % venue)
        if strategy is None:
            strategy = "basis" if ("--basis" in argv or "--close-hedge" in argv) else "targets"
        ini.write_text("[live]\nvenue = %s\nstate_dir = %s\nstrategy = %s\n" % (venue, (self.root / "cli").as_posix(), strategy))
        with patch.object(run, "authorize") as authorize, patch.object(run, "execute") as execute:
            code = run.main(["--config", str(ini)] + list(argv))
        return code, authorize, execute

    def test_cli_flags(self):
        code, authorize, execute = self.cli("--basis", "--once")
        self.assertEqual((code, execute.call_count), (0, 1))
        code, _, execute = self.cli("--close-hedge", "--once", "--switch-multi-assets-off")
        self.assertEqual((code, execute.call_count), (0, 1))
        for argv in (["--basis", "--targets", "t.json"], ["--basis", "--close-hedge"], ["--basis", "--loop"],
                     ["--basis", "--validate", "--dry-run"], ["--basis", "--strategy", "m:f"],
                     ["--switch-multi-assets-off", "--basis"], ["--once"]):
            with self.subTest(argv):
                code, _, execute = self.cli(*argv)
                self.assertEqual((code, execute.call_count), (1, 0))
        self.output.truncate(0)
        code, _, execute = self.cli("--basis", "--once", venue="bybit_linear")
        self.assertEqual((code, execute.call_count), (1, 0))
        self.assertIn("Basis: not available yet on this exchange", self.output.getvalue())
        code, _, execute = self.cli("--targets", "t.json", "--once", venue="bybit_linear")
        self.assertEqual((code, execute.call_count), (0, 1))  # targets mode is unchanged

    def test_cli_refuses_when_flags_and_settings_strategy_disagree(self):
        for argv, strategy in ((("--basis", "--once"), "targets"), (("--close-hedge", "--once"), "targets"),
                               (("--targets", "t.json", "--once"), "basis")):
            with self.subTest(argv):
                self.output.truncate(0)
                code, authorize, execute = self.cli(*argv, strategy=strategy)
                self.assertEqual((code, execute.call_count, authorize.call_count), (1, 0, 0))
                self.assertIn("settings say strategy=%s" % strategy, self.output.getvalue())

    # ---- the Multi-Assets switch: refused or no answer
    def test_switch_tells_a_refusal_from_a_missing_answer(self):
        silent = (VenueError(0), VenueError(200, "transport"), VenueError(400, "response"), VenueError(503, "http"), VenueError(400, "-1007"))
        for on in (True, False):
            for error in silent + (VenueError(400, "-4171"),):
                with self.subTest(on=on, status=error.status, code=error.code):
                    refused = error.code == "-4171"
                    ex = BasisExchange() if on else self.hedged()
                    ex.multi = not on
                    eng = self.engine(ex, **(dict(allow_multi_assets_switch=True) if on else {}))
                    self.output.seek(0)
                    self.output.truncate()
                    with patch.object(eng.venue, "set_multi_assets", side_effect=error) as switch:
                        if on:
                            with self.assertRaises(Stop) as stop:
                                basis.run(eng)
                            text = str(stop.exception)
                            self.assertFalse(ex.placed)
                        else:
                            basis.close(eng, switch_off=True)
                            text = self.output.getvalue()
                    switch.assert_called_once_with(on)
                    if refused:
                        self.assertIn("the exchange refused", text)
                        self.assertIn("(code -4171)", text)
                        self.assertNotIn("No answer", text)
                    else:
                        self.assertIn("No answer came from the exchange for the switch of Multi-Assets Mode %s. It may have gone through "
                                      "all the same. Look at your positions on the exchange's screen first, then run again." %
                                      ("on" if on else "off"), text)
                        self.assertNotIn("the exchange refused", text)
                    events = [json.loads(line)["event"] for line in eng.log_path.read_text(encoding="utf-8").splitlines()]
                    self.assertIn("multi_assets_switch_refused" if refused else "multi_assets_switch_no_answer", events)

    def test_an_unreadable_answer_to_the_switch_is_no_answer(self):
        ex = BasisExchange()
        _, venue = ex.bind(self.root / "switch")
        for answer in ([], {}, dict(msg="?"), dict(code=None)):
            with self.subTest(answer=answer), patch.object(venue, "request", return_value=answer), self.assertRaises(VenueError) as caught:
                venue.set_multi_assets(True)
            self.assertEqual(caught.exception.code, "response")

    def test_basis_execute_paper_uses_no_engine_and_close_in_paper_is_refused(self):
        ex = BasisExchange()
        cfg, v = ex.bind(self.root / "cli_paper", paper_btc=D("0.1"))
        args = types.SimpleNamespace(close_hedge=False, keys_file=None, resume=False, reset_loss_reference=False,
                                     switch_multi_assets_off=False)
        with patch.object(run, "Engine", side_effect=AssertionError("paper must not open an engine")):
            run.basis_execute(args, cfg, v, "paper")
            args.close_hedge = True
            with self.assertRaisesRegex(Stop, "Paper has no hedge"):
                run.basis_execute(args, cfg, v, "paper")

    # ---- documents
    def test_no_public_file_holds_a_performance_number(self):
        texts = dict(public_texts())
        self.assertIn("docs/BASIS.md", texts)
        self.assertGreater(len(texts), 60)
        found = [hit for name, text in texts.items() for hit in hits(PERFORMANCE, name, text)]
        self.assertEqual(found, [], "performance numbers in public files")
        # The rule works: each of these, planted in a copy in memory, is caught.
        basis_text = texts["docs/BASIS.md"]
        for planted in ("+82" ".8%", "the account earned 14" " % in 2025", "a median of 3.1" " bp per day", "Shar" "pe 1.4",
                        "largest drawdown 7" ".5%"):
            self.assertEqual(len(hits(PERFORMANCE, "copy", basis_text + "\n" + planted + "\n")), 1, planted)

    def test_no_public_file_names_the_removed_part(self):
        found = [hit for name, text in public_texts() for hit in hits(REMOVED, name, text)]
        self.assertEqual(found, [], "names of the removed part in public files")
        for planted in ("https://data.binance." "vision", "kit/pan" "el.py", "from kit.live.fr" "esh import load", "docs/METHOD" "OLOGY.md"):
            self.assertEqual(len(hits(REMOVED, "copy", planted)), 1, planted)

    def test_one_order_request_is_written_without_an_s(self):
        for assets, line in (({"BTC": D("0.1")}, "live: 1 order request; hedge verified"), ({"BTC": D("0.1"), "ETH": D("1.5")}, "live: 2 order requests; hedge verified")):
            ex = BasisExchange()
            ex.assets = assets
            eng = self.engine(ex, max_order_usdt=5000)
            basis.run(eng)
            self.assertIn(line, self.output.getvalue())
        basis.run(self.engine(ex, again=eng))
        self.assertIn("live: 0 order requests; hedge verified", self.output.getvalue())
        for weights, line in (({}, "live: 0 order requests; equity="), ({"ETHUSDT": D("0.05")}, "live: 1 order request; equity="),
                              ({"ETHUSDT": D("0.05"), "BTCUSDT": D("0.05")}, "live: 2 order requests; equity=")):
            self.n += 1
            live_engine(MockExchange("binance_um"), self.root / ("t%d" % self.n)).run(target(weights))
            self.assertIn(line, self.output.getvalue())

    def test_docs_say_there_is_no_record_and_name_every_risk(self):
        text = (ROOT / "docs" / "BASIS.md").read_text(encoding="utf-8")
        self.assertNotIn("## Record", text)
        block = " ".join(text.split("\n## No performance numbers\n", 1)[1].split("\n## ", 1)[0].split())
        for needed in ("We give no performance numbers.", "There is no real-money record.",
                       "What you receive is funding minus fees, and it can be negative.",
                       "Before you start, look at the current funding of BTCUSDT and ETHUSDT on the exchange's own screen."):
            self.assertIn(needed, block)
        risks = ("custody", "haircut", "auto-exchange", "funding can stay negative", "auto-deleveraging",
                 "Multi-Assets Mode shares margin", "exposure grows when prices rise", "fees and taxes", "no live record")
        texts = {n: (ROOT / n).read_text(encoding="utf-8").lower()
                 for n in ("docs/BASIS.md", "DISCLAIMER.md", "docs/USER_GUIDE.md", "docs/APP.md", "kit/live/disclosure.txt")}
        for name, body in texts.items():
            for risk in risks:
                self.assertIn(risk.lower(), body, (name, risk))
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("The kit has one built-in strategy, Basis (BTC/ETH carry, docs/BASIS.md); you can also run your own "
                      "targets.", readme)
        self.assertIn("Nothing in it promises a profit.", readme)
        self.assertNotIn("The kit contains no trading strategy", readme)
        plain = "If you sign up with our referral code, the exchange pays us part of the trading fees you pay."
        for name in ("README.md", "docs/ACCESS.md", "kit/app/static/index.html"):
            self.assertIn(plain, (ROOT / name).read_text(encoding="utf-8"), name)
        self.assertLess(readme.index("Built-in strategy: Basis"), readme.index("## Who can use this kit"))
        self.assertIn("docs/BASIS.md", readme.split("## Who can use this kit")[0])

    def test_html_and_js_know_every_setting(self):
        js = (ROOT / "kit/app/static/app.js").read_text(encoding="utf-8")
        shown = set(re.findall(r"^    (\w+): \[", js.split("const fields = {", 1)[1].split("};", 1)[0], re.M))
        self.assertEqual(shown, set(Settings.__dataclass_fields__))
        html = (ROOT / "kit/app/static/index.html").read_text(encoding="utf-8")
        for needed in ("basis-panel", "close-button", "allow-switch", "switch-off", "basis-schedule", "00:05 UTC"):
            self.assertIn(needed, html)
        self.assertNotIn("contains no trading strategy", html)
    # ---- findings from the 2026-11-11 trial and security review
    def test_refused_limits_do_not_switch_multi_assets_mode_on(self):
        for kw in (dict(max_gross_usdt=100), dict(max_orders_per_run=1), dict(max_order_usdt=10)):
            for mode in ("live", "demo"):
                with self.subTest(kw=kw, mode=mode):
                    ex = BasisExchange()
                    ex.multi = False
                    self.refused(ex, "Basis refused", mode=mode, allow_multi_assets_switch=True, **kw)
                    self.assertFalse(ex.multi)
        ex = BasisExchange()
        ex.multi = False
        ex.assets = {"USDT": D(100)}
        self.refused(ex, "holds no BTC or ETH", allow_multi_assets_switch=True)
        self.assertFalse(ex.multi)
        ex = BasisExchange()  # limits that fit still switch it on, as before
        ex.multi = False
        basis.run(self.engine(ex, "live", allow_multi_assets_switch=True))
        self.assertTrue(ex.multi)

    def test_a_refusal_after_the_switch_says_the_mode_is_still_on(self):
        ex = BasisExchange()
        ex.multi = False
        with patch.object(basis, "loss_check", side_effect=Stop("test refusal")), self.assertRaises(Stop):
            basis.run(self.engine(ex, "live", allow_multi_assets_switch=True))
        self.assertTrue(ex.multi)
        self.assertIn(basis.SWITCHED_LINE, self.output.getvalue())
        ex.multi = False
        with patch.object(basis, "loss_check", side_effect=Stop("test refusal")), self.assertRaises(Stop) as caught:
            basis.run(self.engine(ex, "live", allow_multi_assets_switch=True))
        self.assertIn("test refusal", str(caught.exception))  # the last line (headline) carries both facts
        self.assertIn("switched on by this run and is still on", str(caught.exception))

    def test_exact_zero_is_shown_as_zero(self):
        rep = dict(coins={"BTC": "0E-8", "ETH": "1.5"}, shorts={"BTCUSDT": "0E-8", "ETHUSDT": "1.5"},
                   mismatch={"BTCUSDT": "0E-8", "ETHUSDT": "0"}, margin_balance="0E-8", maintenance_margin="0E-8",
                   margin_ratio=None, exposure=None, funding_7d=None, funding_30d=None, warnings=[], info=[])
        text = basis.show(rep)
        self.assertNotIn("0E-8", text)
        self.assertIn("margin balance 0 | maintenance margin 0 |", text)
        self.assertIn("ETH: wallet 1.5", text)

    def test_demo_needs_no_withdrawal_switch_because_demo_cannot_withdraw(self):
        ex = BasisExchange()
        cfg, v = ex.bind(self.root / "demo", environment="demo", max_gross_usdt=10000, max_order_usdt=1000)
        self.assertTrue(cfg.refuse_withdraw_permission)  # the default rail stays on
        Path(cfg.state_dir).mkdir(parents=True)
        Path(cfg.state_dir, "LIVE_CONFIRM.txt").write_text(cfg.confirmation() + "\n")
        basis.run(Engine(cfg, v, "demo"))
        self.assertTrue(ex.placed)

    def test_transfer_permissions_count_like_withdrawal_and_the_refusal_names_the_setting(self):
        for name in ("withdraw", "transfer"):
            ex = BasisExchange()
            setattr(ex, name, True)
            eng = self.engine(ex, "live")
            with self.assertRaises(Stop) as caught:
                basis.run(eng)
            self.assertIn("withdrawal permission", str(caught.exception))
            self.assertIn("refuse_withdraw_permission", str(caught.exception))
            self.assertEqual(ex.posts(), [])

    def test_confirmation_line_covers_strategy_and_partial_book_for_the_cli(self):
        base = Settings().confirmation()
        self.assertIn(" strategy=targets allow_partial_book=off", base)
        self.assertNotEqual(base, Settings(strategy="basis").confirmation())
        self.assertNotEqual(base, Settings(allow_partial_book=True).confirmation())

    def test_account_lock_name_does_not_expose_the_uid(self):
        eng = self.engine(BasisExchange(), "dry")
        eng.account_uid = "123456789"
        folder = Path.home() / ".noahedge" / "locks"
        plain = hashlib.sha256(json.dumps([eng.cfg.venue, eng.account_environment, eng.account_uid]).encode()).hexdigest() + ".lock"
        with eng.account_lock():
            names = [p.name for p in folder.glob("*.lock")]
        self.assertEqual(len(names), 1)
        self.assertNotEqual(names[0], plain)  # an unsalted hash of a UID can be brute-forced back
        self.assertTrue((folder / ".salt").is_file())
        with eng.account_lock():
            self.assertEqual([p.name for p in folder.glob("*.lock")], names)  # the same account keeps the same lock
        eng.account_uid = "123456780"
        with eng.account_lock():
            self.assertNotEqual([p.name for p in folder.glob("*.lock")], names)



def main():
    result = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromTestCase(BasisTests))
    print("Basis offline: %d tests, %d failures, %d errors" % (result.testsRun, len(result.failures), len(result.errors)))
    assert result.wasSuccessful(), "Basis offline suite failed"


if __name__ == "__main__":
    main()
