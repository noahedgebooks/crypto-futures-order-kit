"""Two-day paper ledger, hand-computed to 1e-12."""
import contextlib
import csv
import io
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from live_mock import ROOT, CUT, MockExchange, target
from kit.live.common import Order
from kit.live.config import number as D
from kit.live.engine import Engine
from kit.live.paper import PaperVenue


class PaperTests(unittest.TestCase):
    def setUp(self):
        access = patch("kit.gate.verify", return_value="12345")
        access.start()
        self.addCleanup(access.stop)

    def test_resume_preserves_costs_and_turnover(self):
        from kit.live.engine import Stop
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            ex = MockExchange("binance_um")
            cfg, v = ex.bind(tmp, max_orders_per_run=1)
            t = target({"ETHUSDT":D("0.1"), "SOLUSDT":D("0.1")})
            with self.assertRaises(Stop):
                Engine(cfg, PaperVenue(v, cfg)).run(t)
            cfg.max_orders_per_run = 2
            result = Engine(cfg, PaperVenue(v, cfg)).run(t, resume=True)
            traded = D("100.014") + D("0.001") * D("99.986") + D("0.999") * D("100.014")
            cost = traded * D("0.00045") + D(2) * D("0.014")
            self.assertEqual(result["equity"], D(1000) - cost)
            self.assertEqual(result["daily"]["cost"], cost / 1000)
            self.assertEqual(result["daily"]["net"], -cost / 1000)
            self.assertEqual(result["daily"]["turnover"], traded / 1000)

    def test_two_day_cost_spread_funding_and_csv_stats(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            ex = MockExchange("binance_um")
            cfg, v = ex.bind(tmp)
            paper = PaperVenue(v, cfg)
            a = Engine(cfg, paper).run(target({"ETHUSDT":D("0.1")}))
            fee1 = D("100.014") * D("0.00045")
            equity1 = D(1000) - D("0.014") - fee1
            self.assertEqual(a["equity"], equity1)
            self.assertEqual(a["daily"]["cost"], (fee1 + D("0.014")) / 1000)
            ex.t += 86400
            ex.prices["ETHUSDT"] = D(110)
            settlement = int(datetime(2026, 11, 3, tzinfo=timezone.utc).timestamp() * 1000)
            ex.funding_rows = [dict(fundingTime=settlement, fundingRate="0.001", markPrice="105")]
            paper2 = PaperVenue(v, cfg)
            b = Engine(cfg, paper2).run(dict(cut="2026-11-03T00:00:00Z", source="own", weights={}))
            fee2 = D("109.9846") * D("0.00045")
            equity2 = equity1 + 10 - D("0.105") - D("0.0154") - fee2
            self.assertEqual(b["equity"], equity2)
            with open(Path(tmp) / "daily_binance_um_paper.csv", newline="") as f:
                daily = [[float(value) for value in row[1:]] for row in [row for row in csv.reader(f) if row][1:]]
            self.assertEqual(len(daily), 2)
            expected = [[0, float((fee1 + D("0.014")) / 1000), 0, 0, float(equity1 / 1000 - 1), float(D("100.014") / 1000), 1, 0, 1],
                                 [float(D(10) / equity1), float((fee2 + D("0.0154")) / equity1), 0, float(-D("0.105") / equity1), float(equity2 / equity1 - 1), float(D("109.9846") / equity1), 0, 0, 1]]
            for row, wanted in zip(daily, expected):
                self.assertEqual(len(row), len(wanted))
                for value, other in zip(row, wanted):
                    self.assertAlmostEqual(value, other, delta=1e-12)
            self.assertFalse(any(r["headers"] for r in ex.requests))
            self.assertFalse(ex.placed)
            self.assertEqual(D(PaperVenue(v, cfg).state["positions"]["ETHUSDT"]), D(0))

    def test_ioc_unfilled_and_idempotent_paper_fill(self):
        with tempfile.TemporaryDirectory() as tmp:
            ex = MockExchange("binance_um")
            cfg, v = ex.bind(tmp)
            paper = PaperVenue(v, cfg)
            paper.instruments(); paper.marks(); paper.account()
            o = Order("ETHUSDT", "BUY", D(1), False, 3, "N", D(100), D("100.001"), "K1")
            self.assertEqual(paper.place(o).state, "canceled")
            o.price, o.client_id = D(101), "K2"
            first = paper.place(o)
            self.assertEqual(paper.place(o), first)
            self.assertEqual(paper.account().positions["ETHUSDT"], D(1))
