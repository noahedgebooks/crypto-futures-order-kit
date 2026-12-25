"""Config, mode gates, disclosure, stale cuts and corrected daily scheduling."""
import contextlib
import io
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timezone
from pathlib import Path
from live_mock import ROOT, CUT, MockExchange, target, live_engine
from kit.live import config
from kit.live.common import atomic, read_json
from kit.live.config import Settings, number as D
from kit.live.engine import Engine, Stop, check_window, parse_cut
from kit.live.run import current_cut, mode_for, next_run_ms


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        access = patch("kit.gate.verify", return_value="12345")
        access.start()
        self.addCleanup(access.stop)

    def test_defaults_and_config_example(self):
        cfg = config.load(ROOT / "examples" / "live_example.ini")
        self.assertEqual(cfg.max_symbols, 49)
        self.assertEqual(cfg.max_gross_usdt, D(1000))
        self.assertEqual(cfg.daily_loss_limit_pct, D(5))
        self.assertEqual(cfg.order_type, "market")
        for args in (dict(max_symbols=50), dict(max_clock_offset_ms=501), dict(cut_utc="24:00"),
                     dict(max_order_usdt=0), dict(max_late_min=0), dict(run_delay_s=2000),
                     dict(order_type="limit"), dict(max_gross_usdt="NaN")):
            with self.assertRaises(ValueError):
                Settings(**args)

    def test_ini_unknown_and_bad_boolean_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.ini"
            for text in ("[live]\nmax_symbls=49", "[live]\nbroker_tag=yes", "[other]\na=b"):
                path.write_text(text)
                with self.assertRaises(ValueError):
                    config.load(path)

    def test_modes(self):
        self.assertEqual(mode_for(), "paper")
        self.assertEqual(mode_for(environment="demo"), "paper")
        self.assertEqual(mode_for(live=True), "live")
        self.assertEqual(mode_for(live=True, environment="demo"), "demo")
        self.assertEqual(mode_for(dry=True), "dry")
        with self.assertRaises(ValueError):
            mode_for(live=True, dry=True)

    def test_confirmation_binds_caps_and_venue_tag(self):
        with tempfile.TemporaryDirectory() as tmp:
            ex = MockExchange("binance_um")
            cfg, v = ex.bind(tmp)
            console = io.StringIO()
            with contextlib.redirect_stdout(console), self.assertRaises(Stop):
                Engine(cfg, v, "live").run(target({}))
            self.assertIn(cfg.confirmation(), console.getvalue())
            self.assertIn("How the publisher may earn", console.getvalue())
            self.assertFalse(ex.requests)
            confirm = Path(tmp) / "LIVE_CONFIRM.txt"
            for suffix in (" broker_tag=off", " max_order_usdt=200", " venue=okx_swap"):
                confirm.write_text(cfg.confirmation() + suffix)
                with contextlib.redirect_stdout(console), self.assertRaises(Stop):
                    Engine(cfg, v, "live").run(target({}))

    def test_first_live_disclosure_and_update_hash(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as console:
            ex = MockExchange("binance_um")
            eng = live_engine(ex, tmp)
            eng.run(target({}))
            self.assertIn("How the publisher may earn", console.getvalue())
            state = read_json(eng.state_path)
            self.assertEqual(len(state["disclosure_hash"]), 64)
            logs = "".join(p.read_text() for p in (Path(tmp) / "logs").glob("*"))
            self.assertIn('"event":"disclosure"', logs)

    def test_cut_window_delay_stale_timezone(self):
        cfg = Settings()
        cut = parse_cut(CUT)
        for seconds in (0, 29, 1801, -1):
            with self.assertRaisesRegex(Stop, "cut 00:00 UTC, and a run starts 30 seconds to 30 minutes after it. To run now, set the daily cut"):
                check_window(cut, (cut.timestamp() + seconds) * 1000, cfg)
        for seconds in (30, 1800):
            check_window(cut, (cut.timestamp() + seconds) * 1000, cfg)
        for text in ("2026-11-02T00:00:00", "2026-11-02T00:00:01Z", "2026-11-02T00:00:00+02:00"):
            with self.assertRaises(Stop):
                parse_cut(text)

    def test_next_cut_uses_corrected_time(self):
        cfg = Settings()
        local = datetime(2026, 11, 1, 23, 59, 59, 900000, tzinfo=timezone.utc).timestamp() * 1000
        corrected = local + 490
        self.assertEqual(current_cut(corrected, cfg).isoformat(), "2026-11-02T00:00:00+00:00")
        due = next_run_ms(corrected, cfg)
        self.assertEqual(due, int(datetime(2026, 11, 2, 0, 0, 30, tzinfo=timezone.utc).timestamp() * 1000))
        self.assertEqual(next_run_ms(due, cfg), due + 86400000)
