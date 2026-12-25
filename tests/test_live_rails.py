"""Shared engine cases run against every venue's HTTP mock."""
import contextlib
import io
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from live_mock import ROOT, CUT, EPOCH, MockExchange, live_engine, target
from kit.live.common import atomic, read_json
from kit.live.config import VENUES, number as D
from kit.live.engine import Engine, Stop


class RailTests(unittest.TestCase):
    def test_two_missing_lookups_allow_only_one_resend(self):
        for venue in VENUES:
            with self.subTest(venue=venue):
                ex = MockExchange(venue)
                ex.faults = ["429", "429", "fill"]
                eng = live_engine(ex, self.root / venue)
                with self.assertRaises(Stop):
                    eng.run(target({ex.symbol("ETH"):D("0.1")}))
                self.assertTrue(Path(eng.cfg.kill_switch_file).exists())
                posts = [r for r in ex.requests if r["method"] == "POST"]
                self.assertEqual(len(posts), 1 if venue == "binance_um" else 2)
                from urllib.parse import parse_qsl
                def cid(r):
                    import json
                    p = dict(parse_qsl(r["query"])) if r["query"] else json.loads(r["body"])
                    return p.get("newClientOrderId", p.get("clOrdId", p.get("orderLinkId", p.get("clientOid"))))
                if len(posts) == 2:
                    self.assertEqual(cid(posts[0]), cid(posts[1]))

    def test_paper_and_dry_are_safe_for_each_venue(self):
        from kit.live.paper import PaperVenue
        for venue in VENUES:
            with self.subTest(venue=venue):
                ex = MockExchange(venue)
                cfg, v = ex.bind(self.root / (venue + "paper"))
                v.credentials = None
                Engine(cfg, PaperVenue(v, cfg)).run(target({ex.symbol("ETH"):D("0.1")}))
                self.assertFalse(ex.placed)
                self.assertFalse(any(any(k.endswith(("SIGN", "TIMESTAMP", "KEY")) for k in r["headers"]) for r in ex.requests))
                ex = MockExchange(venue)
                cfg, v = ex.bind(self.root / (venue + "dry"), refuse_withdraw_permission=venue not in ("bitget_usdtm", "bitget_uta"))
                Engine(cfg, v, "dry").run(target({ex.symbol("ETH"):D("0.1")}))
                self.assertFalse(any(r["method"] == "POST" for r in ex.requests))

    def setUp(self):
        access = patch("kit.gate.verify", return_value="12345")
        access.start()
        self.addCleanup(access.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.output = io.StringIO()
        self.capture = contextlib.redirect_stdout(self.output)
        self.capture.__enter__()

    def tearDown(self):
        self.capture.__exit__(None, None, None)
        self.tmp.cleanup()

    def test_phases_reduce_then_increase_then_new(self):
        for venue in VENUES:
            with self.subTest(venue=venue):
                ex = MockExchange(venue)
                a, b, c = (ex.symbol(x) for x in ("ETH", "SOL", "ADA"))
                ex.positions = {a:D(2), b:D(1)}
                eng = live_engine(ex, self.root / venue)
                eng.run(target({a:D("-0.1"), b:D("0.15"), c:D("0.05")}))
                fields = ex.placed
                self.assertEqual([r.get("symbol", r.get("instId")) for r in fields], [a, b, a, c])
                self.assertEqual(ex.positions[a], D(-1))
                self.assertEqual(ex.positions[b], D("1.5"))

    def test_refused_close_and_partial_close_block_flip(self):
        for venue in VENUES:
            for fault in ("reject", "partial", "expired"):
                with self.subTest(venue=venue, fault=fault):
                    ex = MockExchange(venue)
                    s = ex.symbol("ETH")
                    ex.positions[s] = D(2)
                    ex.faults = [fault]
                    eng = live_engine(ex, self.root / (venue + fault))
                    eng.run(target({s:D("-0.1")}))
                    self.assertGreater(ex.positions[s], 0)
                    self.assertLessEqual(len(ex.placed), 1)

    def test_symbol_count_includes_dust_open_and_conditional(self):
        for venue in VENUES:
            with self.subTest(venue=venue):
                ex = MockExchange(venue)
                ex.add_symbols(47)
                ex.positions = {ex.symbol("S%02d" % n):D("0.0001") for n in range(47)}
                ex.orders = {ex.symbol("XRP")}
                ex.conditional = {ex.symbol("DOGE")}
                eng = live_engine(ex, self.root / venue)
                eng.run(target({ex.symbol("ETH"):D("0.1")}))
                self.assertEqual(len(ex.placed), 0)

    def test_new_refusal_does_not_count_symbol(self):
        for venue in VENUES:
            with self.subTest(venue=venue):
                ex = MockExchange(venue)
                ex.faults = ["reject", "fill"]
                eng = live_engine(ex, self.root / venue, max_symbols=2)
                eng.run(target({ex.symbol("ETH"):D("0.1"), ex.symbol("SOL"):D("0.05")}))
                self.assertEqual(ex.positions.get(ex.symbol("SOL")), D("0.5"))

    def test_clock_490_runs_510_refuses(self):
        for venue in VENUES:
            for offset in (490, 510):
                with self.subTest(venue=venue, offset=offset):
                    ex = MockExchange(venue)
                    ex.offset = offset
                    eng = live_engine(ex, self.root / (venue + str(offset)))
                    if offset == 510:
                        with self.assertRaises(ValueError):
                            eng.run(target({ex.symbol("ETH"):D("0.1")}))
                        self.assertFalse(ex.placed)
                    else:
                        eng.run(target({ex.symbol("ETH"):D("0.1")}))
                        self.assertTrue(ex.placed)
                        self.assertAlmostEqual(eng.venue.http.offset_ms, offset, delta=1)

    def test_timestamp_fault_retries_once(self):
        for venue in VENUES:
            with self.subTest(venue=venue):
                ex = MockExchange(venue)
                ex.faults = ["clock", "fill"]
                eng = live_engine(ex, self.root / venue)
                if venue == "binance_um":
                    with self.assertRaises(Stop):
                        eng.run(target({ex.symbol("ETH"):D("0.1")}))
                    self.assertFalse(ex.placed)
                    continue
                result = eng.run(target({ex.symbol("ETH"):D("0.1")}))
                self.assertEqual(result["orders_sent"], 2)
                self.assertEqual(len(ex.placed), 1)

    def test_unknown_outcomes_found_and_missing(self):
        for venue in VENUES:
            for fault in ("before_timeout", "after_timeout", "500", "429"):  # only a 429 refusal may be sent again
                with self.subTest(venue=venue, fault=fault):
                    ex = MockExchange(venue)
                    ex.faults = [fault, "fill"]
                    eng = live_engine(ex, self.root / (venue + fault))
                    if fault in ("before_timeout", "500") or (venue == "binance_um" and fault == "429"):
                        with self.assertRaises(Stop):
                            eng.run(target({ex.symbol("ETH"):D("0.1")}))
                        self.assertEqual(len([r for r in ex.requests if r["method"] == "POST"]), 1)
                        continue
                    eng.run(target({ex.symbol("ETH"):D("0.1")}))
                    self.assertEqual(len(ex.placed), 1)
                    posts = [r for r in ex.requests if r["method"] == "POST"]
                    self.assertEqual(len(posts), 1 if fault == "after_timeout" else 2)
                    if len(posts) == 2:
                        self.assertEqual(posts[0]["body"], posts[1]["body"])  # Binance has timestamp in query, id is checked below.
                    if fault == "429":
                        self.assertGreater(ex.t - EPOCH, 2)

    def test_lookup_failure_kills_and_ban_stops(self):
        for venue in VENUES:
            for fault in ("before_timeout", "418"):
                with self.subTest(venue=venue, fault=fault):
                    ex = MockExchange(venue)
                    ex.lookup_fails = True
                    ex.faults = [fault]
                    eng = live_engine(ex, self.root / (venue + fault))
                    with self.assertRaises(Stop):
                        eng.run(target({ex.symbol("ETH"):D("0.1")}))
                    self.assertEqual(Path(eng.cfg.kill_switch_file).exists(), fault != "418")
                    self.assertFalse(ex.placed)

    def test_kill_at_start_and_during_run(self):
        for venue in VENUES:
            with self.subTest(venue=venue):
                ex = MockExchange(venue)
                eng = live_engine(ex, self.root / venue)
                stop = Path(eng.cfg.kill_switch_file)
                stop.write_text("operator stop")
                with self.assertRaises(Stop):
                    eng.run(target({}))
                self.assertFalse(ex.requests)
                stop.unlink()
                def after_first(path):
                    if ex.requests[-1]["method"] == "POST":
                        stop.write_text("operator stop")
                ex.on_send = after_first
                with self.assertRaises(Stop):
                    eng.run(target({ex.symbol("ETH"):D("0.1"), ex.symbol("SOL"):D("0.1")}))
                self.assertEqual(len(ex.placed), 1)
                self.assertEqual(stop.read_text(), "operator stop")

    def test_loss_limit_and_reset(self):
        for venue in VENUES:
            with self.subTest(venue=venue):
                ex = MockExchange(venue)
                ex.equity = D(950)
                eng = live_engine(ex, self.root / venue)
                atomic(eng.state_path, dict(equity="1000"))
                with self.assertRaises(Stop):
                    eng.run(target({}))
                self.assertIn("daily loss", Path(eng.cfg.kill_switch_file).read_text())
                self.assertFalse(ex.placed)
                Path(eng.cfg.kill_switch_file).unlink()
                eng.run(target({}), reset_loss_reference=True)

    def test_resume_new_ids_and_no_duplicate_fills(self):
        for venue in VENUES:
            with self.subTest(venue=venue):
                ex = MockExchange(venue)
                eng = live_engine(ex, self.root / venue, max_orders_per_run=1)
                t = target({ex.symbol("ETH"):D("0.1"), ex.symbol("SOL"):D("0.1")})
                with self.assertRaises(Stop):
                    eng.run(t)
                self.assertEqual(len(ex.placed), 1)
                with self.assertRaises(Stop):
                    eng.run(t)
                result = eng.run(t, resume=True)
                self.assertEqual(result["run_number"], 2)
                self.assertEqual(len(ex.placed), 2)
                self.assertEqual(result["daily"]["turnover"], D("0.2"))
                ids = [r.get("newClientOrderId", r.get("clOrdId", r.get("orderLinkId", r.get("clientOid")))) for r in ex.placed]
                self.assertNotEqual(ids[0][11], ids[1][11])
                with self.assertRaises(Stop):
                    eng.run(t, resume=True)

    def test_pending_restart_lookup_required(self):
        ex = MockExchange("binance_um")
        eng = live_engine(ex, self.root / "pending")
        atomic(eng.state_path, dict(cut=CUT.replace("Z", "+00:00"), run_number=1, finished=False,
                                    pending=dict(symbol="ETHUSDT", client_id="KUNRESOLVED")))
        with self.assertRaises(Stop):
            eng.run(target({}), resume=True)
        self.assertTrue(Path(eng.cfg.kill_switch_file).exists())

    def test_instrument_restrictions_reduce_only_and_excluded_untouched(self):
        for venue in VENUES:
            with self.subTest(venue=venue):
                ex = MockExchange(venue)
                names = ("INDEX", "STOCK", "PRE", "USDC", "HALT", "DEL", "RISK")
                ex.positions = {ex.symbol(s):D(1) for s in names}
                eng = live_engine(ex, self.root / venue, allow_partial_book=True)
                eng.run(target({ex.symbol(s):D("0.1") for s in names}))
                for s in names[:4]:
                    self.assertEqual(ex.positions[ex.symbol(s)], D(1))
                for s in names[4:]:
                    self.assertEqual(ex.positions[ex.symbol(s)], D(0))
                self.assertTrue(all(r["reduceOnly"] in (("yes",) if venue == "bitget_uta" else ("true", True, "YES")) for r in ex.placed))

    def test_account_mode_permission_and_portfolio_refusals(self):
        for venue in VENUES:
            for field in ("one_way", "withdraw", "supported"):
                with self.subTest(venue=venue, field=field):
                    ex = MockExchange(venue)
                    ex.positions[ex.symbol("ETH")] = D(1)
                    setattr(ex, field, field == "withdraw")
                    eng = live_engine(ex, self.root / (venue + field), refuse_withdraw_permission=True)
                    with self.assertRaises(Stop):
                        eng.run(target({}))
                    self.assertFalse(ex.placed)

    def test_dry_and_validate(self):
        ex = MockExchange("binance_um")
        cfg, v = ex.bind(self.root)
        result = Engine(cfg, v, "dry").run(target({"ETHUSDT":D("0.1")}))
        self.assertEqual(result["orders_sent"], 0)
        self.assertFalse(ex.placed)
        cfg, v = ex.bind(self.root / "validate")
        Engine(cfg, v, "dry").run(target({"ETHUSDT":D("0.1")}), validate=True)
        self.assertEqual(len(ex.placed), 1)
        self.assertFalse(ex.positions)
        self.assertTrue(any(r["path"].endswith("/order/test") for r in ex.requests))
