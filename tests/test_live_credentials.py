"""Markers must stay in signed wire fields, never logs, state, console or errors."""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from live_mock import ROOT, MARKERS, MockExchange, live_engine, target
from kit.live import keys
from kit.live.config import VENUES, number as D
from kit.live.http import Transport


class CredentialTests(unittest.TestCase):
    def setUp(self):
        access = patch("kit.gate.verify", return_value="12345")
        access.start()
        self.addCleanup(access.stop)

    def test_reflected_response_metadata_cannot_leak_markers(self):
        from kit.live.common import Account
        for venue in VENUES:
            ex = MockExchange(venue)
            cfg, v = ex.bind(ROOT / "tests" / "unused")
            ex.headers = {"X-MBX-USED-WEIGHT-1M":MARKERS[0]}
            with self.assertRaises(Exception) as caught:
                v.server_time_ms()
            self.assertNotIn(MARKERS[0], str(v.http.records))
            self.assertNotIn(MARKERS[0], str(caught.exception))
        with self.assertRaises(ValueError):
            Account(D(1000), {MARKERS[0]:D(1)})

    def test_markers_absent_from_every_artifact_and_exception(self):
        with tempfile.TemporaryDirectory() as tmp:
            console = io.StringIO()
            for venue in VENUES:
                ex = MockExchange(venue)
                eng = live_engine(ex, Path(tmp) / venue)
                with contextlib.redirect_stdout(console):
                    eng.run(target({ex.symbol("ETH"):D("0.1")}))
                self.assertEqual(repr(eng.venue.credentials), "Credentials(<redacted>)")
                def leaking(*args):
                    raise OSError(" ".join(MARKERS))
                eng.venue.http.send = leaking
                with self.assertRaises(Exception) as caught:
                    eng.venue.server_time_ms()
                for marker in MARKERS:
                    self.assertNotIn(marker, str(caught.exception))
                    self.assertNotIn(marker, console.getvalue())
                    self.assertNotIn(marker, str(eng.venue.http.records))
                    for p in Path(tmp).rglob("*"):
                        if p.is_file():
                            self.assertNotIn(marker, p.read_text(encoding="utf-8"), str(p))
                for r in ex.requests:
                    self.assertIn(r["host"], eng.venue.http.allowed)
                    if r["method"] == "POST":
                        self.assertNotIn(MARKERS[1], str(r))

    def test_host_refused_before_connection(self):
        attempts = []
        http = Transport("binance_um", send=lambda *a: attempts.append(a))
        for host in ("evil.example", "fapi.binance.com:443", "fapi.binance.com.evil.example", "http://fapi.binance.com"):
            with self.assertRaises(ValueError):
                http.request("GET", host, "/x", headers={"credential":MARKERS[0]})
        self.assertEqual(attempts, [])
        with self.assertRaises(ValueError):
            Transport("okx_swap", host="evil.example")

    def test_file_in_kit_or_state_refused_without_read(self):
        with patch.object(Path, "read_text", side_effect=AssertionError("must not read")):
            with self.assertRaises(ValueError):
                keys.load("binance_um", ROOT / "state", ROOT / "tests" / "fake.txt")
            with self.assertRaises(ValueError):
                keys.load("binance_um", Path.home() / "outside-state", Path.home() / "outside-state" / "fake.txt")

    def test_environment_and_external_named_file(self):
        for venue in VENUES:
            prefix = "KIT_" + venue.upper() + "_API"
            env = {prefix + k:v for k, v in zip(("_KEY", "_SECRET", "_PASSPHRASE"), MARKERS)}
            with patch.dict(os.environ, env, clear=True):
                c = keys.load(venue, ROOT / "tests" / "state")
                self.assertEqual(c.identity, MARKERS[0])
                self.assertEqual(c.signing, MARKERS[1])
            # Simulate an external file without writing outside the authorized folder.
            path = ROOT.parent / "synthetic-external-credentials.txt"
            with patch.object(Path, "read_text", return_value="\n".join(k + "=" + v for k, v in env.items())):
                c = keys.load(venue, ROOT / "tests" / "state", path)
                self.assertEqual(c.phrase, MARKERS[2])
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(ValueError):
            keys.load("binance_um", ROOT / "tests" / "state")
