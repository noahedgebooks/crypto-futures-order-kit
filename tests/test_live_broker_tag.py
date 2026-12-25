"""Wire attribution contract, including all known third-party IDs in design section 3."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from urllib.parse import parse_qsl
from live_mock import ROOT, MockExchange, live_engine, target
from kit.live.common import broker_id
from kit.live.config import VENUES, number as D

DENY = ("x-cvBPrNm9", "x-xcKtGhcu", "x-TKT5PX2F", "e847386590ce4dBC", "CCXT", "p4sve", "ccxt")
TAG = {"binance_um":"TestLink", "okx_swap":"TestCode", "bybit_linear":"TestBroker", "bitget_usdtm":"TestChannel", "bitget_uta":"TestUTAChannel"}


class BrokerTests(unittest.TestCase):
    def setUp(self):
        access = patch("kit.gate.verify", return_value="12345")
        access.start()
        self.addCleanup(access.stop)

    def test_wire_switch_placeholder_and_attribution_place(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            for venue in VENUES:
                for setting in ("on", "off", "pending", "invalid"):
                    with self.subTest(venue=venue, setting=setting):
                        ex = MockExchange(venue)
                        eng = live_engine(ex, Path(tmp) / (venue + setting), broker_tag=setting != "off")
                        value = "BROKER_ID_PENDING" if setting == "pending" else "bad\r\n" if setting == "invalid" else TAG[venue]
                        eng.venue.tag = broker_id(venue, setting != "off", {venue:value})
                        Path(eng.cfg.state_dir, "LIVE_CONFIRM.txt").write_text(eng.cfg.confirmation(eng.venue.tag))
                        eng.run(target({ex.symbol("ETH"):D("0.1")}))
                        for r in ex.requests:
                            wire = json.dumps(r)
                            for denied in DENY:
                                self.assertNotIn(denied, wire)
                            h = r["headers"]
                            self.assertNotIn("source", h)
                            self.assertNotIn("X-Gate-Channel-Id", h)
                            self.assertFalse(any(k.startswith("KC-API-PARTNER") for k in h))
                            if r["method"] != "POST":
                                continue
                            p = dict(parse_qsl(r["query"])) if r["query"] else json.loads(r["body"])
                            on = setting == "on"
                            self.assertEqual(str(p.get("newClientOrderId", "")).startswith("x-"), on and venue == "binance_um")
                            self.assertEqual(p.get("tag"), TAG[venue] if on and venue == "okx_swap" else None)
                            self.assertEqual(h.get("Referer"), TAG[venue] if on and venue == "bybit_linear" else None)
                            self.assertEqual(h.get("X-CHANNEL-API-CODE"), TAG[venue] if on and venue in ("bitget_usdtm", "bitget_uta") else None)
                            self.assertNotIn("X-Referer", h)
                            if on:
                                self.assertEqual(wire.count(TAG[venue]), 1)
                            else:
                                self.assertNotIn(TAG[venue], wire)
                                self.assertNotIn("BROKER_ID_PENDING", wire)
            self.assertFalse(any(n == "ccxt" or n.startswith("ccxt.") for n in sys.modules))

    def test_format_checks_and_length_bound(self):
        self.assertFalse(broker_id("binance_um", True, {"binance_um":"a" * 14}))
        self.assertFalse(broker_id("okx_swap", True, {"okx_swap":"a" * 17}))
        for venue in ("bybit_linear", "bitget_usdtm", "bitget_uta"):
            self.assertFalse(broker_id(venue, True, {venue:"a" * 65}))
            self.assertFalse(broker_id(venue, True, {venue:"bad tag"}))
        ex = MockExchange("binance_um")
        cfg, v = ex.bind(ROOT / "tests" / "unused")
        v.tag = "a" * 13
        self.assertEqual(len(v.wire_id("K" * 21)), 36)
