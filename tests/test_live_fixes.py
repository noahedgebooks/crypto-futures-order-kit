"""FIX_FIRST regression cases; fake accounts only, with a socket ban in the suite."""
import contextlib
import copy
import io
import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch
from live_mock import ROOT, CUT, EPOCH, MARKERS, MockExchange, live_engine, target
from kit.live import config, engine, keys, plan, run
from kit.live.common import Account, Fill, Order, VenueError, atomic, read_json, symbol_ok
from kit.live.config import Settings, VENUES, number as D
from kit.live.engine import Engine, Stop, live_gate
from kit.live.http import Transport


class FixTests(unittest.TestCase):
    def setUp(self):
        referral = patch("kit.gate.verify", return_value="12345")
        referral.start()
        self.addCleanup(referral.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.capture = contextlib.redirect_stdout(io.StringIO())
        self.capture.__enter__()

    def tearDown(self):
        self.capture.__exit__(None, None, None)
        self.tmp.cleanup()

    def order(self, ex):
        return Order(ex.symbol("ETH"), "BUY", D(1), False, 3, "N", D(100), client_id="KFAULT1")

    def args(self, **kw):
        values = dict(live=True, dry_run=False, targets=str(self.root / "targets.json"), strategy=None,
                      keys_file=None, resume=False, reset_loss_reference=False, validate=False,
                      clear_pending=None, confirm_venue_checked=False)
        values.update(kw)
        return types.SimpleNamespace(**values)

    def test_h1a_accepted_post_lookup_errors_poll_then_unknown(self):
        for name in VENUES[1:]:
            ex = MockExchange(name)
            eng = live_engine(ex, self.root / name, max_symbols=2)
            original = eng.venue.lookup
            calls = [0]
            def flaky(*a):
                calls[0] += 1
                if calls[0] == 1:
                    raise VenueError(400, "10001")
                return original(*a)
            with patch.object(eng.venue, "lookup", side_effect=flaky):
                result = eng.send(self.order(ex))
            self.assertEqual(result.state, "filled", name)
            self.assertGreaterEqual(calls[0], 2)
            self.assertEqual(len(ex.placed), 1)
            ex = MockExchange(name)
            eng = live_engine(ex, self.root / (name + "unresolved"))
            with patch.object(eng.venue, "lookup", side_effect=VenueError(400, "10001")):
                with self.assertRaisesRegex(Stop, "unknown"):
                    eng.send(self.order(ex))
            self.assertIn("pending", read_json(eng.state_path))

    def test_h1b_unknown_body_codes_at_any_status_lookup(self):
        # These conservative values are assumptions until official tables can be checked online.
        codes = {"binance_um": ("-1006", "-1007"), "okx_swap": ("50004",),
                 "bybit_linear": ("10000", "10016"), "bitget_usdtm": ("40010",), "bitget_uta": ("40010",)}
        for name, values in codes.items():
            for code in values:
                for status in (200, 400, 503):
                    with self.subTest(venue=name, code=code, status=status):
                        ex = MockExchange(name)
                        eng = live_engine(ex, self.root / (name + code + str(status)))
                        original = ex.send
                        def uncertain(method, host, path, query, body, headers):
                            result = original(method, host, path, query, body, headers)
                            if method == "POST":
                                field = "retCode" if name == "bybit_linear" else "code"
                                return status, {}, {field:code}
                            return result
                        eng.venue.http.send = uncertain
                        self.assertEqual(eng.send(self.order(ex)).state, "filled")
                        self.assertEqual(len(ex.placed), 1)

    def test_h1c_2xx_broken_body_or_rate_header_lookup(self):
        for name in VENUES:
            for fault in ("truncated", "non_json", "rate"):
                ex = MockExchange(name)
                eng = live_engine(ex, self.root / (name + fault))
                original = ex.send
                def broken(method, *a):
                    result = original(method, *a)
                    if method == "POST":
                        if fault == "rate":
                            return 200, {"X-MBX-USED-WEIGHT-1M":"odd"}, result[2]
                        return 200, {}, '{"unfinished":' if fault == "truncated" else "not json"
                    return result
                eng.venue.http.send = broken
                self.assertEqual(eng.send(self.order(ex)).state, "filled", (name, fault))
                self.assertEqual(len(ex.placed), 1)

    def test_h1_transport_408_and_clock_lookup_before_retry(self):
        for name in VENUES:
            for error in (VenueError(200, "transport"), VenueError(408, "http"),
                          VenueError(400, next(iter(engine.CLOCK_CODES)))):
                ex = MockExchange(name)
                eng = live_engine(ex, self.root / (name + error.code + str(error.status)))
                with patch.object(eng.venue, "place", side_effect=error) as post, \
                     patch.object(eng.venue, "lookup", return_value=Fill("filled", D(1), D(100))) as lookup:
                    self.assertEqual(eng.send(self.order(ex)).state, "filled")
                self.assertEqual(post.call_count, 1)
                lookup.assert_called_once()

    def test_h1_resend_refusal_rechecks_first_order(self):
        for name in VENUES[1:]:
            for refused in (VenueError(400, "10001"), Fill("rejected")):
                ex = MockExchange(name)
                eng = live_engine(ex, self.root / (name + type(refused).__name__))
                with patch.object(eng.venue, "place", side_effect=[VenueError(429, "http"), refused]), \
                     patch.object(eng.venue, "lookup", side_effect=[None, Fill("filled", D(1), D(100))]) as lookup:
                    self.assertEqual(eng.send(self.order(ex)).state, "filled")
                    self.assertEqual(lookup.call_count, 2)

    # ---- "the exchange refused" and "no answer came" are two different things
    SILENT = (VenueError(0), VenueError(200, "transport"), VenueError(400, "http"), VenueError(400, "response"),
              VenueError(408, "http"), VenueError(500, "http"), VenueError(503, "123"), KeyError("orderId"), IndexError(),
              AttributeError(), TypeError())

    def failed_order(self, name, error, folder, found=None):
        ex = MockExchange(name)
        eng = live_engine(ex, self.root / folder)
        out = io.StringIO()
        with patch.object(eng.venue, "place", side_effect=error) as post, \
             patch.object(eng.venue, "lookup", return_value=found), contextlib.redirect_stdout(out):
            try:
                result = eng.send(self.order(ex))
            except Stop as stop:
                result = str(stop)
        return eng, post.call_count, result, out.getvalue()

    def test_order_without_an_answer_is_said_so_and_never_sent_again(self):
        for name in VENUES:
            for n, error in enumerate(self.SILENT + tuple(VenueError(400, c) for c in sorted(engine.UNKNOWN_CODES[name]))):
                with self.subTest(venue=name, error=repr(error), code=getattr(error, "code", "")):
                    eng, posts, text, _ = self.failed_order(name, error, "%s_silent%d" % (name, n))
                    self.assertEqual(posts, 1)
                    for needed in ("No answer came from the exchange for the order", "It may have gone through all the same",
                                   "Look at your positions on the exchange's screen first, then run again.", "order state unknown"):
                        self.assertIn(needed, text)
                    self.assertNotIn("refused", text)
                    self.assertLessEqual(len(text), 500)  # the app shows no more of a headline
                    self.assertIn("pending", read_json(eng.state_path))
                    self.assertEqual(Path(eng.cfg.kill_switch_file).read_text().strip(), "order state unknown")

    def test_refused_order_shows_the_code_and_the_run_goes_on(self):
        for name in VENUES:
            with self.subTest(venue=name):
                eng, posts, fill, out = self.failed_order(name, VenueError(400, "-2019"), name + "_refused")
                self.assertEqual((posts, fill.state, fill.code), (1, "rejected", "-2019"))
                self.assertIn("The exchange refused the order", out)
                self.assertIn("(code -2019)", out)
                self.assertNotIn("No answer", out)
                self.assertNotIn("pending", read_json(eng.state_path))
                self.assertFalse(Path(eng.cfg.kill_switch_file).exists())

    def test_rate_limit_refusal_that_stays_unclear_is_not_called_no_answer(self):
        eng, posts, text, _ = self.failed_order("binance_um", VenueError(429, "http"), "limit")
        self.assertEqual(posts, 1)
        self.assertIn("The exchange refused the order", text)
        self.assertIn("(code HTTP 429)", text)
        self.assertNotIn("No answer", text)

    def test_answer_without_a_final_result_is_not_called_no_answer(self):
        for name in VENUES:
            with self.subTest(venue=name):
                ex = MockExchange(name)
                eng = live_engine(ex, self.root / (name + "_open"))
                with patch.object(eng.venue, "place", return_value=Fill("open")) as post, self.assertRaises(Stop) as stop:
                    eng.send(self.order(ex))
                self.assertEqual(post.call_count, 1)
                self.assertIn("The exchange gave no final result for the order", str(stop.exception))
                self.assertIn("Look at your positions on the exchange's screen first", str(stop.exception))
                self.assertNotIn("No answer came", str(stop.exception))

    def test_late_first_order_cannot_fill_twice(self):
        """The request is on its way, the time limit passes, the first lookup finds nothing, then the exchange fills it.
        This exchange compares client IDs only among open orders, so a second request would fill as well."""
        for name in VENUES:
            with self.subTest(venue=name):
                ex = MockExchange(name)
                eng = live_engine(ex, self.root / (name + "_late"))
                filled = []

                def place(order):
                    filled.append(order.quantity)
                    if len(filled) == 1:
                        raise VenueError(0, "transport")
                    return Fill("filled", order.quantity, D(100))
                with patch.object(eng.venue, "place", side_effect=place), patch.object(eng.venue, "lookup", return_value=None), \
                     self.assertRaises(Stop):
                    eng.send(self.order(ex))
                self.assertEqual(len(filled), 1)

    def test_next_run_after_no_answer_sends_nothing_before_it_reads_order_and_positions(self):
        for name in VENUES:
            with self.subTest(venue=name):
                ex = MockExchange(name)
                symbol = ex.symbol("ETH")
                weights = target({symbol: D("0.1")})
                eng = live_engine(ex, self.root / (name + "_next"))
                ex.faults, real = ["after_timeout"], eng.venue.lookup  # filled, but no answer and not to be found yet
                eng.venue.lookup = lambda *a: None
                with self.assertRaisesRegex(Stop, "No answer came"):
                    eng.run(weights)
                eng.venue.lookup = real
                held, posts = ex.positions[symbol], lambda: sum(r["method"] == "POST" for r in ex.requests)
                self.assertGreater(held, 0)
                self.assertEqual(posts(), 1)
                stop = Path(eng.cfg.kill_switch_file)
                with self.assertRaisesRegex(Stop, "kill switch present"):  # start again: the STOP file refuses
                    eng.run(weights)
                stop.unlink()
                with self.assertRaisesRegex(Stop, "--resume"):  # STOP file taken away: the open order still refuses
                    eng.run(weights)
                self.assertEqual(posts(), 1)
                ex.requests.clear()
                self.assertEqual(eng.run(weights, resume=True)["orders_sent"], 0)  # the position read is already the target
                self.assertEqual((posts(), ex.positions[symbol]), (0, held))

    def test_app_start_after_no_answer_is_refused_and_never_resumes_by_itself(self):
        from kit.app import server
        ex = MockExchange("binance_um")
        eng = live_engine(ex, self.root)
        atomic(self.root / "targets.json", target({ex.symbol("ETH"): D("0.1")}))
        command = server.run_command(self.root / "app.ini", "live")  # what the app starts for every press of the button
        self.assertNotIn("--resume", command)
        argv = command[command.index("--config"):]
        out = io.StringIO()
        ex.faults = ["before_timeout"]
        with patch.object(config, "load", return_value=eng.cfg), patch.object(run, "adapter", return_value=eng.venue), \
             patch.object(keys, "load", return_value=eng.venue.credentials), contextlib.redirect_stdout(out):
            codes = [run.main(argv), run.main(argv)]
            Path(eng.cfg.kill_switch_file).unlink()
            codes.append(run.main(argv))
        self.assertEqual(codes, [1, 1, 1])
        self.assertEqual(sum(r["method"] == "POST" for r in ex.requests), 1)
        lines = out.getvalue().splitlines()
        self.assertTrue(any(line.startswith("No answer came from the exchange for the order") for line in lines))
        self.assertIn("kill switch present", lines)
        self.assertEqual(lines[-1], "cut already attempted; unfinished runs require --resume")  # a later cut: "pending order requires"

    def test_h1_filled_orders_increment_running_symbol_count(self):
        # A refused phase-1 close leaves a slot occupied: planning alone cannot enforce this cap.
        for name in VENUES:
            ex = MockExchange(name)
            ex.positions = {ex.symbol("BTC"):D(1)}
            ex.faults = ["reject", "fill", "fill"]
            eng = live_engine(ex, self.root / name, max_symbols=2)
            eng.run(target({ex.symbol("ETH"):D("0.1"), ex.symbol("SOL"):D("0.09")}))
            self.assertEqual(len([q for q in ex.positions.values() if q]), 2)
            self.assertEqual(len(ex.placed), 1)

    def test_h1_all_venue_faults_preserve_symbol_cap(self):
        for name in VENUES:
            ex = MockExchange(name)
            ex.positions = {ex.symbol("BTC"):D(1)}
            ex.faults = ["reject", "fill", "fill"]
            eng = live_engine(ex, self.root / name, max_symbols=2)
            original = ex.send
            def broken(method, *a):
                result = original(method, *a)
                return (200, {}, "broken") if method == "POST" else result
            eng.venue.http.send = broken
            eng.run(target({ex.symbol("ETH"):D("0.1"), ex.symbol("SOL"):D("0.09")}))
            self.assertEqual(len([q for q in ex.positions.values() if q]), 2, name)

    def test_h2_real_shape_instruments_and_account_count(self):
        data = read_json(ROOT / "tests/fixtures/live/binance_exchange_info.json")
        self.assertEqual(len(data["symbols"]), 30)
        odd = [r["symbol"] for r in data["symbols"] if not symbol_ok(r["symbol"])]
        self.assertEqual(len(odd), 9)
        ex = MockExchange("binance_um")
        ex.rows = data["symbols"]
        cfg, v = ex.bind(self.root)
        info = v.instruments()
        self.assertTrue(info["BTCUSDT"].managed)
        self.assertFalse(set(odd) & set(info))
        ex.positions = {s:D(1) for s in odd[:3]}
        ex.orders, ex.conditional = set(odd[3:6]), set(odd[6:])
        self.assertEqual(v.account().counted(), set(odd))
        cfg.max_symbols = 9
        p = plan.build({"ETHUSDT":D("0.1")}, v.account(), info, v.marks(), cfg)
        self.assertFalse(p["orders"])

    def test_malformed_instrument_row_is_skipped_not_fatal(self):
        # 2026-11-09 demo host: ELSAUSDT (status PENDING_TRADING, a listing not yet open) had PRICE_FILTER tickSize "0", which used
        # to stop every run with "invalid instrument sizing". Pre-launch listings can look like this on production too.
        data = read_json(ROOT / "tests/fixtures/live/binance_exchange_info.json")
        rows = copy.deepcopy(data["symbols"])
        bad = next(r for r in rows if r["symbol"] == "ETHUSDT")
        for f in bad["filters"]:
            if f["filterType"] == "PRICE_FILTER":
                f["tickSize"] = "0"
        ex = MockExchange("binance_um")
        ex.rows = rows
        cfg, v = ex.bind(self.root)
        info = v.instruments()
        self.assertNotIn("ETHUSDT", info)
        self.assertTrue(info["BTCUSDT"].managed)

    def test_h2_opt_in_network_includes_binance_and_defaults_skip(self):
        import test_live_network
        with patch.object(run, "adapter", side_effect=AssertionError("network disabled")):
            test_live_network.main([])
        names = []
        def fake(cfg):
            names.append(cfg.venue)
            ex = MockExchange(cfg.venue)
            return ex.bind(self.root / cfg.venue)[1]
        with patch.object(run, "adapter", side_effect=fake):
            test_live_network.main(["--network"])
        self.assertEqual(tuple(names), VENUES)

    def test_h3_loop_refuses_reset_and_resume_before_any_work(self):
        for flag in ("--reset-loss-reference", "--resume"):
            with patch.object(config, "load") as load:
                self.assertEqual(run.main(["--config", "unused", "--targets", "unused", "--loop", flag]), 1)
                load.assert_not_called()

    def test_m1_demo_environment_has_separate_credentials(self):
        for name in VENUES:
            prefix = "KIT_" + name.upper()
            prod = {prefix + "_API" + k:v for k, v in zip(("_KEY", "_SECRET", "_PASSPHRASE"), MARKERS)}
            demo = {prefix + "_DEMO_API" + k:"demo-" + v for k, v in zip(("_KEY", "_SECRET", "_PASSPHRASE"), MARKERS)}
            with patch.dict(os.environ, prod, clear=True), self.assertRaises(ValueError):
                keys.load(name, self.root, environment="demo")
            with patch.dict(os.environ, dict(prod, **demo), clear=True):
                self.assertEqual(keys.load(name, self.root, environment="demo").identity, "demo-" + MARKERS[0])

    def test_m1_demo_requires_demo_confirmation_before_keys(self):
        for name in VENUES[:3]:
            ex = MockExchange(name)
            cfg, v = ex.bind(self.root / name, environment="demo", refuse_withdraw_permission=False)
            atomic(self.root / "targets.json", target({}))
            with patch.object(keys, "load", side_effect=AssertionError("must gate first")):
                with self.assertRaisesRegex(Stop, "confirmation"):
                    run.execute(self.args(), cfg, v)
            Path(cfg.state_dir).mkdir()
            confirm = Path(cfg.state_dir) / "LIVE_CONFIRM.txt"
            confirm.write_text(cfg.confirmation().replace("DEMO ", "LIVE "))
            with self.assertRaisesRegex(Stop, "confirmation"):
                Engine(cfg, v, "demo").run(target({}))
            confirm.write_text(cfg.confirmation())
            self.assertTrue(cfg.confirmation().startswith("DEMO "))
            Engine(cfg, v, "demo").run(target({}))

    def test_m1_bitget_demo_disabled_before_transport(self):
        with self.assertRaisesRegex(ValueError, "Bitget demo disabled"):
            Transport("bitget_usdtm", "demo")

    def test_m2_binance_never_resends_even_if_missing(self):
        ex = MockExchange("binance_um")
        eng = live_engine(ex, self.root)
        with patch.object(eng.venue, "place", side_effect=VenueError(0)) as post, \
             patch.object(eng.venue, "lookup", return_value=None):
            with self.assertRaisesRegex(Stop, "unknown"):
                eng.send(self.order(ex))
        self.assertEqual(post.call_count, 1)
        self.assertIn("pending", read_json(eng.state_path))

    def test_m3_unmapped_nonzero_refuses_before_closing_held_book(self):
        for name in VENUES:
            ex = MockExchange(name)
            ex.positions = {ex.symbol("ETH"):D(1)}
            eng = live_engine(ex, self.root / name)
            with self.assertRaisesRegex(ValueError, "cannot be mapped"):
                eng.run(target({"NOTFOUNDUSDT":D("0.1")}))
            self.assertFalse(ex.placed)
            eng.cfg.allow_partial_book = True
            # allow_partial_book is part of the confirmation line: the old line is stale until it is written again.
            with self.assertRaisesRegex(Stop, "confirmation"):
                eng.run(target({"NOTFOUNDUSDT":D("0.1")}))
            (self.root / name / "LIVE_CONFIRM.txt").write_text(eng.cfg.confirmation() + "\n")
            eng.run(target({"NOTFOUNDUSDT":D("0.1")}))
            self.assertEqual(ex.positions[ex.symbol("ETH")], 0)

    def test_m3_managed_only_automap_and_digit_exact_name(self):
        ex = MockExchange("okx_swap")
        cfg, v = ex.bind(self.root)
        info, marks = v.instruments(), v.marks()
        other = copy.copy(info["BTC-USDT-SWAP"])
        other.symbol, other.managed = "BTC-USDC-SWAP", False
        info[other.symbol] = other
        p = plan.build({"BTCUSDT":D("0.1")}, Account(D(1000)), info, marks, cfg)
        self.assertIn("BTC-USDT-SWAP", p["targets"])
        ex = MockExchange("binance_um")
        cfg, v = ex.bind(self.root)
        p = plan.build({"1000PEPEUSDT":D("0.1")}, Account(D(1000)), v.instruments(), v.marks(), cfg)
        self.assertTrue(p["orders"])

    def test_m3_ambiguous_managed_mapping_refuses(self):
        ex = MockExchange("okx_swap")
        cfg, v = ex.bind(self.root)
        info = v.instruments()
        other = copy.copy(info["BTC-USDT-SWAP"])
        other.symbol = "BTC2-USDT-SWAP"
        info[other.symbol] = other
        with self.assertRaisesRegex(ValueError, "cannot be mapped"):
            plan.build({"BTCUSDT":D("0.1")}, Account(D(1000)), info, v.marks(), cfg)

    def test_m4_confirmation_binds_effective_id_and_permission(self):
        ex = MockExchange("binance_um")
        eng = live_engine(ex, self.root)
        cfg = eng.cfg
        self.assertIn("broker_tag=on:none", cfg.confirmation())
        self.assertIn("refuse_withdraw_permission=on", cfg.confirmation())
        for tag in ("Activated1", "Activated2"):
            with self.assertRaisesRegex(Stop, "confirmation"):
                live_gate(cfg, tag)
        confirm = self.root / "LIVE_CONFIRM.txt"
        confirm.write_text(cfg.confirmation("Activated1"))
        live_gate(cfg, "Activated1")
        cfg.refuse_withdraw_permission = False
        with self.assertRaisesRegex(Stop, "confirmation"):
            live_gate(cfg, "Activated1")
        cfg.broker_tag = False
        self.assertIn("broker_tag=off", cfg.confirmation())

    def test_m5_cli_confirmation_then_order_key_before_strategy(self):
        ex = MockExchange("binance_um")
        cfg, v = ex.bind(self.root)
        atomic(self.root / "targets.json", target({}))
        cfg_path = self.root / "live.ini"
        argv = ["--config", str(cfg_path), "--targets", str(self.root / "targets.json"), "--live", "--once"]
        with patch.object(config, "load", return_value=cfg), patch.object(run, "adapter", return_value=v), \
             patch.object(keys, "load", side_effect=AssertionError("confirmation must precede credentials")):
            self.assertEqual(run.main(argv), 1)
        self.assertFalse(ex.requests)
        (self.root / "LIVE_CONFIRM.txt").write_text(cfg.confirmation())
        events = []
        v.credentials = None
        def strategy(cut):
            self.assertEqual(v.credentials.identity, MARKERS[0])
            events.append("strategy")
            return {}
        def credentials(*a):
            events.append("credentials")
            return keys.Credentials(*MARKERS)
        with patch.object(config, "load", return_value=cfg), patch.object(run, "adapter", return_value=v), \
             patch.object(keys, "load", side_effect=credentials), \
             patch.object(run.importlib, "import_module", return_value=types.SimpleNamespace(weights=strategy)):
            self.assertEqual(run.main(argv + ["--strategy", "trusted:weights"]), 0)
        self.assertEqual(events, ["credentials", "credentials", "strategy"])
        cfg.stop_file("live").write_text("operator stop")
        with patch.object(config, "load", return_value=cfg), patch.object(run, "adapter") as make:
            self.assertEqual(run.main(argv), 1)
            make.assert_not_called()

    def test_m5_phase2_boundary_reads_new_account_symbols(self):
        for name in VENUES:
            ex = MockExchange(name)
            eng = live_engine(ex, self.root / name, max_symbols=1)
            original = eng.venue.account
            calls = [0]
            def changed():
                calls[0] += 1
                if calls[0] == 2:
                    ex.conditional.add(ex.symbol("BTC"))
                return original()
            with patch.object(eng.venue, "account", side_effect=changed):
                eng.run(target({ex.symbol("ETH"):D("0.1")}))
            self.assertFalse(ex.placed, name)

    def test_m5_loop_gates_before_public_clock_and_accepts_plain_loop(self):
        for environment in ("production", "demo"):
            ex = MockExchange("binance_um")
            cfg, v = ex.bind(self.root / environment, environment=environment)
            with patch.object(config, "load", return_value=cfg), patch.object(run, "adapter", return_value=v), \
                 patch.object(run.time, "sleep", side_effect=AssertionError("gate must precede waiting")):
                self.assertEqual(run.main(["--config", "unused", "--targets", "unused", "--live", "--loop"]), 1)
            self.assertFalse(ex.requests)
        ex = MockExchange("binance_um")
        cfg, v = ex.bind(self.root)
        executions = []
        def once(args, cfg, public):
            executions.append((args.reset_loss_reference, args.resume))
            cfg.stop_file("paper").write_text("operator stop")
        with patch.object(config, "load", return_value=cfg), patch.object(run, "adapter", return_value=v), \
             patch.object(run, "next_run_ms", return_value=int(ex.t * 1000)), \
             patch.object(run, "execute", side_effect=once):
            self.assertEqual(run.main(["--config", "unused", "--targets", "unused", "--loop"]), 1)
        self.assertEqual(executions, [(False, False)])

    def test_m5_each_order_rechecks_cut_window(self):
        for name in VENUES:
            ex = MockExchange(name)
            eng = live_engine(ex, self.root / name)
            original = eng.venue.place
            def late(order):
                result = original(order)
                ex.t = EPOCH + 1801
                return result
            with patch.object(eng.venue, "place", side_effect=late), self.assertRaisesRegex(Stop, "outside the run window"):
                eng.run(target({ex.symbol("ETH"):D("0.1"), ex.symbol("SOL"):D("0.09")}))
            self.assertEqual(len(ex.placed), 1)

    def test_m6_release_documents(self):
        self.assertFalse((ROOT / "docs/LIVE_DESIGN.md").exists())
        design = (ROOT / "docs/dev/LIVE_DESIGN.md").read_text(encoding="utf-8")
        for stale in ("Nothing in this file is built yet", "## 16.", "## 17.", "E1.json", "regulator warned"):
            self.assertNotIn(stale, design)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("about a minute", readme)
        self.assertIn("docs/LIVE.md", readme.split("## Layout", 1)[1].split("### Live orders", 1)[0])

    def test_low_loss_stop_is_separate_per_mode(self):
        ex = MockExchange("binance_um")
        cfg, v = ex.bind(self.root)
        for mode in ("paper", "dry", "demo"):
            c = copy.copy(cfg)
            active = v
            if mode == "demo":
                c, active = ex.bind(self.root, environment="demo")
            (self.root / "LIVE_CONFIRM.txt").write_text(c.confirmation())
            eng = Engine(c, active, mode)
            eng.state = dict(equity="1000")
            with self.assertRaisesRegex(Stop, "daily loss"):
                eng.loss(D(900), False)
            self.assertFalse(Path(cfg.kill_switch_file).exists())
            self.assertTrue(c.stop_file(mode).exists())
        (self.root / "LIVE_CONFIRM.txt").write_text(cfg.confirmation())
        Engine(cfg, v, "live").check_stop()

    def test_low_explicit_pending_clear_cli_requires_ack_and_exact_id(self):
        ex = MockExchange("binance_um")
        eng = live_engine(ex, self.root)
        pending = dict(symbol="ETHUSDT", client_id="KNEVERARRIVED")
        atomic(eng.state_path, dict(pending=pending, pending_contract="1", equity="1000"))
        Path(eng.cfg.kill_switch_file).write_text("order state unknown\n")
        argv = ["--config", "unused", "--live", "--clear-pending", "KNEVERARRIVED"]
        with patch.object(config, "load", return_value=eng.cfg), patch.object(run, "adapter", return_value=eng.venue), \
             patch.object(keys, "load", return_value=keys.Credentials(*MARKERS)):
            self.assertEqual(run.main(argv), 1)
            self.assertIn("pending", read_json(eng.state_path))
            self.assertEqual(run.main(argv[:-1] + ["KWRONG", "--confirm-venue-checked"]), 1)
            lock = self.root / ("LOCK_" + eng.key)
            lock.write_text("active")
            self.assertEqual(run.main(argv + ["--confirm-venue-checked"]), 1)
            lock.unlink()
            self.assertEqual(run.main(argv + ["--confirm-venue-checked"]), 0)
        state = read_json(eng.state_path)
        self.assertNotIn("pending", state)
        self.assertEqual(state["pending_cleared"]["order"], pending)
        self.assertEqual(state["equity"], "1000")
        self.assertTrue(Path(eng.cfg.kill_switch_file).exists())
        self.assertFalse(ex.requests)

    def test_low_decimal_wire_never_uses_exponents(self):
        for name in VENUES:
            ex = MockExchange(name)
            cfg, v = ex.bind(self.root)
            order = self.order(ex)
            order.quantity, order.price = D("1E-8"), D("1E+8")
            p = v.parameters(order)
            self.assertEqual(p.get("quantity", p.get("sz", p.get("qty", p.get("size")))), "0.00000001")
            self.assertEqual(p.get("price", p.get("px")), "100000000")

    def test_low_disclosure_and_privacy_allow_only_configured_broker_values(self):
        import privacy_scan
        tag = "".join(("Approved", "Broker", "42", "AB"))
        ids = {v:"BROKER_ID_PENDING" for v in VENUES}
        ids["bybit_linear"] = tag
        with patch("kit.live.common.read_json", return_value=ids):
            text = engine.disclosure(Settings(venue="bybit_linear"), tag)
        self.assertIn("bybit_linear=" + tag, text)
        self.assertNotIn("no approved broker IDs", text)
        folder = self.root / "scan"
        live = folder / "kit/live"
        live.mkdir(parents=True)
        atomic(live / "broker_ids.json", ids)
        (live / "example.txt").write_text(tag)
        self.assertEqual(privacy_scan.scan(folder), [])
        (live / "example.txt").write_text(tag + "Leak9")
        self.assertTrue(any(r[2] == "credential-like token" for r in privacy_scan.scan(folder)))

    def test_low_strategy_failure_cannot_read_account_or_send_orders(self):
        ex = MockExchange("binance_um")
        eng = live_engine(ex, self.root)
        def broken(cut):
            raise ValueError("strategy failure")
        with patch.object(run.importlib, "import_module", return_value=types.SimpleNamespace(weights=broken)), \
             patch.object(keys, "load", return_value=keys.Credentials(*MARKERS)) as load, \
             patch.object(eng.venue, "account") as account, patch.object(eng.venue, "place") as place, \
             self.assertRaisesRegex(ValueError, "strategy failure"):
            run.execute(self.args(strategy="trusted:weights"), eng.cfg, eng.venue)
        load.assert_called_once()
        account.assert_not_called()
        place.assert_not_called()

    def test_low_config_paths_resolve_from_config_folder(self):
        folder = self.root / "config"
        folder.mkdir()
        p = folder / "run.ini"
        for text in ("[live]\nstate_dir=./state\nkill_switch_file=./halt", "[live]\n"):
            p.write_text(text)
            cfg = config.load(p)
            self.assertEqual(Path(cfg.state_dir), folder / ("state" if "state_dir=" in text else "live_state"))
            if "kill_switch_file=" in text:
                self.assertEqual(Path(cfg.kill_switch_file), folder / "halt")

    def test_low_late_window_upper_bound(self):
        with self.assertRaises(ValueError):
            Settings(max_late_min=121)
        self.assertEqual(Settings(max_late_min=120).max_late_min, 120)

    def test_low_zero_slippage_rejected_during_config(self):
        with self.assertRaises(ValueError):
            Settings(order_type="ioc", max_slippage_bp=0)

    def test_low_log_redacts_json_escaped_credentials(self):
        ex = MockExchange("binance_um")
        cfg, v = ex.bind(self.root)
        v.credentials = keys.Credentials('quote"id', "slash\\signing", 'phrase\\"value')
        eng = Engine(cfg, v, "dry")
        eng.log_path = self.root / "events.jsonl"
        values = (v.credentials.identity, v.credentials.signing, v.credentials.phrase)
        eng.log("echo", values=list(values))
        text = eng.log_path.read_text()
        for value in values:
            self.assertNotIn(value, text)
            self.assertNotIn(json.dumps(value)[1:-1], text)
        self.assertEqual(json.loads(text)["values"], ["<redacted>"] * 3)
        v.credentials = keys.Credentials('"', "\\")
        eng.log("echo", values=['"', "\\"])
        self.assertEqual(json.loads(eng.log_path.read_text().splitlines()[-1])["values"], ["<redacted>"] * 2)
