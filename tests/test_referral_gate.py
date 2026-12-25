"""Signed-license regressions: TEST-ONLY RSA fixture, synthetic accounts, no sockets."""
import base64
import contextlib
import copy
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, quote, quote_plus

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from kit import gate
from kit.live import engine, keys, run
from kit.live.common import APPROVED, PAPER_APPROVED, Order, VenueError, atomic, broker_id, read_json, credential_fingerprint
from kit.live.config import Settings, VENUES
from kit.live.engine import Engine, Stop
from kit.live.http import Transport
from kit.live.keys import Credentials
from live_mock import MockExchange, target

NOW = datetime(2026, 11, 9, tzinfo=timezone.utc)
KEY, SECRET, PHRASE = "synthetic-access-key", "synthetic-access-secret", "synthetic-access-phrase"
UID, CHILD = "98765432101", "87654321012"
HOLDER = "synthetic-license-holder"
TEST_KEY = json.loads((ROOT / "tests/fixtures/license_test_key.json").read_text())
HEADERS = {"binance_um": "X-MBX-APIKEY", "bybit_linear": "X-BAPI-API-KEY",
           "okx_swap": "OK-ACCESS-KEY", "bitget_usdtm": "ACCESS-KEY", "bitget_uta": "ACCESS-KEY"}


def signed(venue="binance_um", key=TEST_KEY, **changes):
    item = dict(v=1, venue=venue, uids=[UID, CHILD], holder=HOLDER,
                issued_utc="2026-11-08T00:00:00Z", expires_utc="2026-12-09T00:00:00Z")
    item.update(changes)
    message = json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    n, d = int(key["n_hex"], 16), int(key["d_hex"], 16)
    k = (n.bit_length() + 7) // 8
    em = (b"\x00\x01" + b"\xff" * (k - 3 - 19 - 32) + b"\x00" +
          bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(message).digest())
    item["sig"] = base64.b64encode(pow(int.from_bytes(em, "big"), d, n).to_bytes(k, "big")).decode()
    return item


def fresh_key(bits=1024):
    """A throwaway RSA key pair, made for one test and never written to a file."""
    def prime():
        while True:
            p = secrets.randbits(bits // 2) | 3 << bits // 2 - 2 | 1
            if p % 65537 != 1 and all(pow(secrets.randbelow(p - 3) + 2, p - 1, p) == 1 for _ in range(20)):
                return p
    p, q = prime(), prime()
    return dict(n_hex="%x" % (p * q), e=65537, d_hex="%x" % pow(65537, -1, (p - 1) * (q - 1)))


class ReferralGateTests(unittest.TestCase):
    def setUp(self):
        for registry in (APPROVED, PAPER_APPROVED, gate.MEMORY_PASSES):
            registry.clear()
            self.addCleanup(registry.clear)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.license = self.root / "license.json"
        self.write_license([signed(v) for v in VENUES])
        self.credentials = Credentials(KEY, SECRET, PHRASE)
        for mock in (patch.dict(os.environ, {"KIT_LICENSE_FILE": str(self.license)}, clear=True),
                     patch.object(Path, "home", return_value=self.root / "home"),
                     patch.object(gate, "PUBLIC_KEY", {k: TEST_KEY[k] for k in ("n_hex", "e")}),
                     patch.object(gate.time, "time", return_value=NOW.timestamp()),
                     patch("socket.create_connection", side_effect=AssertionError("offline test attempted a connection")),
                     patch.object(Transport, "_https", side_effect=AssertionError("unmocked transport"))):
            mock.start()
            self.addCleanup(mock.stop)
        self.console = io.StringIO()
        capture = contextlib.redirect_stdout(self.console)
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)
        self.requests = []

    def write_license(self, item):
        atomic(self.license, item)

    def http(self, venue="binance_um", uid=UID, response=None, status=200, error=None, host="", offset=0):
        stamp = int(NOW.timestamp() * 1000 + offset)
        bodies = {"binance_um": {"uid": int(uid)},
                  "bybit_linear": {"retCode": 0, "result": {"parentUid": "11111", "userID": uid}},
                  "okx_swap": {"code": "0", "data": [{"mainUid": "11111", "uid": uid}]},
                  "bitget_usdtm": {"code": "00000", "data": {"parentId": "11111", "userId": uid}},
                  "bitget_uta": {"code": "00000", "data": {"parentId": "11111", "userId": uid}}}
        clocks = {"binance_um": {"serverTime": stamp},
                  "bybit_linear": {"retCode": 0, "result": {"timeNano": str(stamp * 1000000)}},
                  "okx_swap": {"code": "0", "data": [{"ts": str(stamp)}]},
                  "bitget_usdtm": {"code": "00000", "data": {"serverTime": str(stamp)}},
                  "bitget_uta": {"code": "00000", "data": {"serverTime": str(stamp)}}}
        def send(*args):
            self.requests.append(args)
            if args[2].endswith("/time"):
                return 200, {}, clocks[venue]
            if error:
                raise error
            return status, {}, bodies[venue] if response is None else response
        return Transport(venue, host=host, send=send, now=lambda: NOW.timestamp(), sleep=lambda _: None)

    def verify(self, venue="binance_um", http=None, credentials=None, **kw):
        kw.setdefault("mode", "dry")  # Paper and Demo pass without a check
        return gate.verify(venue, credentials or self.credentials, self.state,
                           transport=http or self.http(venue), now=kw.pop("now", NOW), **kw)

    def refuse(self, code=3, **kw):
        with self.assertRaises(SystemExit) as caught:
            self.verify(**kw)
        self.assertEqual(caught.exception.code, code)
        self.assertIn("See docs/ACCESS.md", self.console.getvalue())

    def args(self, **kw):
        values = dict(live=False, dry_run=False, targets=str(self.root / "targets.json"), strategy=None,
                      keys_file=None, resume=False, reset_loss_reference=False, validate=False,
                      clear_pending=None, confirm_venue_checked=False, loop=False)
        values.update(kw)
        atomic(values["targets"], target({}))
        return types.SimpleNamespace(**values)

    def cli(self, cfg, flags=()):
        args = self.args()
        return ["--config", "unused", "--targets", args.targets] + list(flags)

    def assert_private(self, extra=()):
        texts = [self.console.getvalue()] + [p.read_text(encoding="utf-8") for p in self.root.rglob("*") if p.is_file() and p != self.license]
        for text in texts:
            for value in (KEY, SECRET, PHRASE, UID, CHILD, HOLDER) + tuple(extra):
                for form in (value, json.dumps(value)[1:-1], quote(value, safe=""), quote_plus(value)):
                    self.assertNotIn(form, text)

    def test_valid_object_and_list_all_venues(self):
        for venue in VENUES:
            self.write_license(signed(venue))
            self.assertTrue(self.verify(venue))
            self.assertEqual(self.requests[-1][0], "GET")
            self.assertEqual(self.requests[-1][-1][HEADERS[venue]], KEY)
        self.write_license([signed(v) for v in VENUES])
        self.assertTrue(self.verify())
        self.assert_private()

    def test_bad_signature_and_tampered_fields(self):
        item = signed()
        item["uids"].append("12345")
        self.write_license(item)
        self.refuse()
        item = signed()
        item["sig"] = base64.b64encode(b"x" * ((int(TEST_KEY["n_hex"], 16).bit_length() + 7) // 8)).decode()
        self.write_license(item)
        self.refuse()
        self.assertFalse((self.state / "referral_ok.json").exists())

    def test_license_signed_with_another_key_than_the_built_in_one_is_refused(self):
        ours, other = fresh_key(), fresh_key()
        for built_in, signer, good in ((ours, ours, True), (ours, other, False), (other, ours, False),
                                       (read_json(ROOT / "kit/access/public_key.json"), ours, False),
                                       (read_json(ROOT / "kit/access/public_key.json"), TEST_KEY, False)):
            self.write_license(signed(key=signer))
            self.requests.clear()
            gate.MEMORY_PASSES.clear()
            with patch.object(gate, "PUBLIC_KEY", {k: built_in[k] for k in ("n_hex", "e")}):
                if good:
                    self.assertTrue(self.verify())
                    self.assertTrue(self.requests)
                else:
                    self.refuse()
                    self.assertEqual(self.requests, [])  # refused before anything is sent

    def test_wrong_venue(self):
        self.write_license(signed("bybit_linear"))
        self.refuse()
        self.assertIn("not covered", self.console.getvalue())

    def test_expired_exact_boundary_and_future_issued(self):
        for fields in ({"expires_utc": "2026-11-09T00:00:00Z"},
                       {"issued_utc": "2026-11-09T00:00:01Z"}):
            self.write_license(signed(**fields))
            self.refuse()
        self.assertFalse((self.state / "referral_ok.json").exists())

    def test_unknown_field_even_when_signed(self):
        self.write_license(signed(extra="forbidden"))
        self.refuse()

    def test_unknown_version_and_invalid_fields(self):
        for changes in ({"v": True}, {"v": 2}, {"uids": [123]}, {"uids": ["abc"]},
                        {"holder": 123}, {"holder": ""}, {"holder": "a" * 40},
                        {"holder": "has_underscore"}, {"holder": "alias\n"}, {"holder": "\u2603"}, {"issued_utc": "2026-11-08T00:00:00"},
                        {"expires_utc": "2026-13-01T00:00:00Z"}):
            self.write_license(signed(**changes))
            self.refuse()
        self.write_license({"v": 1})
        self.refuse()

    def test_bad_base64_wrong_length_and_out_of_range_signature(self):
        n = int(TEST_KEY["n_hex"], 16)
        k = (n.bit_length() + 7) // 8
        for sig in ("!bad!", "YQ==", base64.b64encode(n.to_bytes(k, "big")).decode(), None):
            item = signed()
            item["sig"] = sig
            self.write_license(item)
            self.refuse()

    def test_missing_broken_and_duplicate_fields(self):
        self.license.unlink()
        self.refuse()
        self.license.write_text("{broken")
        self.refuse()
        self.license.write_text(json.dumps(signed())[:-1] + ', "v": 1}')
        self.refuse()

    def test_default_license_location(self):
        home = self.root / "home"
        (home / ".noahedge").mkdir(parents=True)
        atomic(home / ".noahedge/license.json", signed())
        with patch.dict(os.environ, {}, clear=True), patch.object(Path, "home", return_value=home):
            self.assertTrue(self.verify())

    def test_uid_not_listed_and_declared_binance_subaccount(self):
        self.write_license(signed(uids=[UID]))
        self.refuse(http=self.http(uid=CHILD))
        self.write_license(signed(uids=[UID, CHILD]))
        self.assertTrue(self.verify(http=self.http(uid=CHILD)))

    def test_parent_uid_cannot_authorize_undeclared_trading_account(self):
        for venue in VENUES[1:]:
            self.write_license(signed(venue, uids=["11111"]))
            self.refuse(venue=venue)

    def test_clock_sync_precedes_signed_uid_read(self):
        self.verify(http=self.http(offset=250))
        self.assertTrue(self.requests[0][2].endswith("/time"))
        self.assertEqual(self.requests[0][-1], {})
        query = parse_qs(self.requests[-1][3])
        self.assertEqual(query["timestamp"], [str(int(NOW.timestamp() * 1000) + 250)])
        unsigned, signature = self.requests[-1][3].rsplit("&signature=", 1)
        self.assertEqual(signature, hmac.new(SECRET.encode(), unsigned.encode(), hashlib.sha256).hexdigest())

    def test_bad_clock_exits_4_before_uid_read(self):
        self.refuse(code=4, http=self.http(offset=501), mode="dry")
        self.assertEqual(len(self.requests), 1)
        self.assertIn("clock", self.console.getvalue())

    def test_regional_okx_host_used_for_clock_and_uid(self):
        self.verify("okx_swap", http=self.http("okx_swap", host="my.okx.com"), host="my.okx.com")
        self.assertEqual({r[1] for r in self.requests}, {"my.okx.com"})
        self.assertEqual(len(self.requests), 2)

    def test_network_error_is_4_and_does_not_blame_key(self):
        self.refuse(code=4, http=self.http(error=TimeoutError(KEY + SECRET + UID)))
        reason = self.console.getvalue().splitlines()[0]
        self.assertIn("connection, firewall and clock", reason)
        self.assertNotIn("key", reason)
        self.assert_private()

    def test_exchange_errors_sanitize_ascii_length_and_private_values(self):
        credentials = Credentials('synthetic-"key', 'synthetic-\\signing', 'synthetic-phrase /')
        values = (credentials.identity, credentials.signing, credentials.phrase, UID, CHILD, HOLDER)
        message = " ".join(form for v in values for form in (v, json.dumps(v)[1:-1], quote(v, safe=""), quote_plus(v)))
        response = {"code": -2015, "msg": message + "\n\x1b\u2603" + "x" * 500}
        self.refuse(code=4, credentials=credentials, http=self.http(response=response, status=400))
        reason = self.console.getvalue().splitlines()[0]
        self.assertIn("code=-2015", reason)
        displayed = reason.split("message=", 1)[1].rsplit(")", 1)[0]
        self.assertLessEqual(len(displayed), 200)
        self.assertTrue(all(32 <= ord(c) <= 126 for c in reason))
        self.assert_private(values)

    def test_invalid_uid_bodies_are_verification_failures(self):
        for body in ({}, {"uid": True}, {"uid": "123"}, {"uid": 0}, {"uid": -1}, {"uid": None}):
            self.refuse(code=4, http=self.http(response=body))

    def test_practice_needs_no_license_key_or_request_and_opens_nothing_real(self):
        self.license.unlink()
        for name in VENUES:
            for mode in ("paper", "demo"):
                with patch.object(gate, "own_uid", side_effect=AssertionError("license read")), \
                     patch.object(gate, "Transport", side_effect=AssertionError("license request")), \
                     patch.object(gate, "licenses", side_effect=AssertionError("license file")):
                    self.assertIs(gate.verify(name, None, self.state, mode=mode), True)
                    self.assertEqual(gate.verify(name, self.credentials, self.state, mode=mode, return_uid=True), "0")
                self.assertFalse(APPROVED)
                for real in ("dry", "live"):
                    self.refuse(venue=name, mode=real)
                    with self.assertRaises(SystemExit):
                        gate.verify(name, None, self.state, mode=real)
                self.assertFalse(APPROVED)
                ex = MockExchange(name)
                _, venue = ex.bind(self.root / name, approved=False)
                with self.assertRaisesRegex(VenueError, "access check required"):
                    venue.account()
                self.assertFalse(ex.requests)
        with self.assertRaises(SystemExit):
            gate.verify("binance_um", self.credentials, self.state, mode="research")
        self.assertFalse(self.requests)

    def practice(self, name, folder, live, host="", weights=None):
        """One run through the CLI path as a user without a license: every request the exchange saw, and the exchange."""
        ex = MockExchange(name)
        cfg = Settings(venue=name, state_dir=str(self.root / folder), environment="demo" if live else "production", host=host)
        if live:
            Path(cfg.state_dir).mkdir()
            (Path(cfg.state_dir) / "LIVE_CONFIRM.txt").write_text(cfg.confirmation())
        venue = run.adapter(cfg, transport=Transport(name, cfg.environment, cfg.host, send=ex.send, now=lambda: ex.t,
                                                     monotonic=lambda: ex.t, sleep=ex.sleep))
        args = self.args(live=live)
        atomic(args.targets, target(weights or {ex.symbol("ETH"): 0.05}))
        prefix = "KIT_" + name.upper()
        env = {prefix + kind + part: kind + part for kind in ("_API", "_VERIFY_API", "_DEMO_API")
               for part in ("_KEY", "_SECRET", "_PASSPHRASE")}
        with patch.dict(os.environ, env), patch.object(gate, "own_uid", side_effect=AssertionError("license read")):
            self.assertTrue(run.execute(args, cfg, venue))
        return ex

    def test_paper_run_without_license_sends_no_signed_request(self):
        self.license.unlink()
        for name in VENUES:
            ex = self.practice(name, name + "paper", live=False)
            self.assertTrue(ex.requests)
            self.assertFalse(ex.placed)
            self.assertFalse([r for r in ex.requests if HEADERS[name] in r["headers"] or "signature=" in r["query"]])
        path = self.root / "binance_umpaper" / "state_binance_um_paper.json"  # clearing a pending paper order needs no license either
        atomic(path, dict(read_json(path), pending=dict(client_id="KPAPER")))
        cfg, venue = MockExchange("binance_um").bind(path.parent, approved=False)
        run.execute(self.args(clear_pending="KPAPER", confirm_venue_checked=True), cfg, venue)
        self.assertNotIn("pending", read_json(path))

    def test_demo_run_without_license_only_signs_for_the_demo_exchange(self):
        from kit.live.http import HOSTS
        self.license.unlink()
        for name, demo in (("binance_um", "demo-fapi.binance.com"), ("bybit_linear", "api-demo.bybit.com"), ("okx_swap", "www.okx.com")):
            self.assertEqual(HOSTS[name]["demo"], (demo,))
            ex = self.practice(name, name + "demo", live=True, host=demo)
            private = [r for r in ex.requests if HEADERS[name] in r["headers"]]
            self.assertTrue(ex.placed)
            self.assertTrue(private)
            self.assertEqual({r["host"] for r in ex.requests}, {demo})
            self.assertEqual({r["headers"][HEADERS[name]] for r in private}, {"_DEMO_API_KEY"})  # a production key in the settings is not used
            if demo in HOSTS[name]["production"]:
                self.assertEqual({r["headers"].get("x-simulated-trading") for r in ex.requests}, {"1"})
            for host in set(HOSTS[name]["production"]) - set(HOSTS[name]["demo"]):  # a host line cannot lead a demo run to a real account
                with self.assertRaisesRegex(ValueError, "allowlisted"):
                    self.practice(name, name + host, live=True, host=host)

    def test_dry_run_on_the_demo_exchange_is_refused(self):
        self.license.unlink()
        for name in ("binance_um", "bybit_linear", "okx_swap"):
            ex = MockExchange(name)
            cfg, venue = ex.bind(self.root / name, approved=False, environment="demo", strategy="targets")
            with patch.object(run.config, "load", return_value=cfg), patch.object(run, "adapter", return_value=venue):
                self.console.seek(0)
                self.console.truncate()
                self.assertEqual(run.main(self.cli(cfg, ("--dry-run",))), 1)
            self.assertIn("Dry run needs the production environment.", self.console.getvalue())
            with self.assertRaisesRegex(ValueError, "mode and environment disagree"):
                Engine(cfg, venue, "dry")
            self.assertFalse(ex.requests)
            self.assertFalse(PAPER_APPROVED)

    def test_partial_verify_never_mixes_keys_or_passphrase(self):
        for venue in VENUES:
            prefix = "KIT_" + venue.upper()
            for slot in ("verify", "demo"):
                env = {prefix + "_" + slot.upper() + "_API_KEY": KEY, prefix + "_API_SECRET": SECRET,
                       prefix + "_API_PASSPHRASE": PHRASE}
                with patch.dict(os.environ, env), self.assertRaisesRegex(ValueError, "missing venue credentials"):
                    keys.load(venue, self.state, environment=slot)

    def test_verify_cannot_authorize_live_or_production_dry(self):
        env = {"KIT_BINANCE_UM_VERIFY_API_KEY": KEY, "KIT_BINANCE_UM_VERIFY_API_SECRET": SECRET}
        for mode in ("dry", "live"):
            with patch.dict(os.environ, env), self.assertRaises(SystemExit) as caught:
                gate.verify("binance_um", None, self.state, self.http(), NOW, mode=mode)
            self.assertEqual(caught.exception.code, 4)
            self.assertIn("VERIFY cannot authorize", self.console.getvalue())

    def test_actual_trading_key_bound_in_dry_and_live_despite_verify(self):
        env = {"KIT_BINANCE_UM_VERIFY_API_KEY": "different-verify-key",
               "KIT_BINANCE_UM_VERIFY_API_SECRET": "different-verify-signing"}
        for mode in ("dry", "live"):
            ex = MockExchange("binance_um")
            cfg, venue = ex.bind(self.root / mode)
            Path(cfg.state_dir).mkdir()
            (Path(cfg.state_dir) / "LIVE_CONFIRM.txt").write_text(cfg.confirmation())
            args = self.args(live=mode == "live", dry_run=mode == "dry", keys_file="synthetic-external-file")
            http = self.http(uid="12345")
            with patch.dict(os.environ, env), patch.object(keys, "load", return_value=self.credentials) as load, \
                 patch.object(gate, "Transport", return_value=http), self.assertRaises(SystemExit) as caught:
                run.execute(args, cfg, venue)
            self.assertEqual(caught.exception.code, 3)
            load.assert_called_once_with(cfg.venue, cfg.state_dir, args.keys_file, "production")
            self.assertEqual(self.requests[-1][-1][HEADERS[cfg.venue]], KEY)

    def test_approved_trading_pair_is_the_engine_pair(self):
        for mode in ("dry", "live"):
            ex = MockExchange("binance_um")
            cfg, venue = ex.bind(self.root / mode)
            Path(cfg.state_dir).mkdir()
            (Path(cfg.state_dir) / "LIVE_CONFIRM.txt").write_text(cfg.confirmation())
            args = self.args(live=mode == "live", dry_run=mode == "dry")
            with patch.object(keys, "load", return_value=self.credentials), \
                 patch.object(gate, "Transport", return_value=self.http()):
                self.assertTrue(run.execute(args, cfg, venue))
            self.assertIs(venue.credentials, self.credentials)
        self.assert_private()

    def test_trading_uid_binding_on_every_venue(self):
        for venue_name in VENUES:
            for mode in ("dry", "live"):
                ex = MockExchange(venue_name)
                cfg, venue = ex.bind(self.root / (venue_name + mode))
                Path(cfg.state_dir).mkdir()
                (Path(cfg.state_dir) / "LIVE_CONFIRM.txt").write_text(cfg.confirmation())
                args = self.args(live=mode == "live", dry_run=mode == "dry")
                prefix = "KIT_" + venue_name.upper() + "_VERIFY_API"
                env = {prefix + "_KEY": "unrelated-verify-key", prefix + "_SECRET": "unrelated-verify-signing"}
                with patch.dict(os.environ, env), patch.object(keys, "load", return_value=self.credentials), \
                     patch.object(gate, "Transport", return_value=self.http(venue_name, uid="12345")), \
                     self.assertRaises(SystemExit) as caught:
                    run.execute(args, cfg, venue)
                self.assertEqual(caught.exception.code, 3)
                self.assertEqual(self.requests[-1][-1][HEADERS[venue_name]], KEY)

    def test_cache_hit_still_requires_credentials(self):
        self.verify()
        with self.assertRaises(SystemExit) as caught:
            gate.verify("binance_um", None, self.state, self.http(), NOW, mode="dry")
        self.assertEqual(caught.exception.code, 4)
        self.assert_private()

    def test_public_time_network_failure_is_4(self):
        http = self.http()
        def offline(*args):
            raise TimeoutError(KEY + SECRET + UID)
        http.send = offline
        self.refuse(code=4, http=http)
        self.assertIn("connection, firewall and clock", self.console.getvalue().splitlines()[0])
        self.assert_private()

    def test_engine_direct_calls_refuse_before_reads_fills_or_orders(self):
        self.license.unlink()
        for mode in ("paper", "dry", "live"):  # "paper" here is a production adapter handed to the engine as paper
            ex = MockExchange("binance_um")
            cfg, venue = ex.bind(self.root / mode)
            Path(cfg.state_dir).mkdir()
            (Path(cfg.state_dir) / "LIVE_CONFIRM.txt").write_text(cfg.confirmation())
            for operation in ("run", "clear_pending"):
                with patch.object(venue, "account") as account, patch.object(venue, "place") as place, \
                     self.assertRaises(SystemExit) as caught:
                    instance = Engine(cfg, venue, mode)
                    getattr(instance, operation)(target({}) if operation == "run" else "KTEST")
                self.assertEqual(caught.exception.code, 3)
                account.assert_not_called()
                place.assert_not_called()

    def test_live_confirmation_before_all_credential_reads(self):
        ex = MockExchange("binance_um")
        cfg, venue = ex.bind(self.root)
        args = self.args(live=True)
        with patch.object(keys, "load") as trading:
            with self.assertRaisesRegex(Stop, "confirmation"):
                run.execute(args, cfg, venue)
            with self.assertRaisesRegex(Stop, "confirmation"):
                Engine(cfg, venue, "live")
            with patch.object(run.config, "load", return_value=cfg):
                self.assertEqual(run.main(self.cli(cfg, ("--live",))), 1)
            trading.assert_not_called()

    def test_main_early_access_gate_before_execute(self):
        self.license.unlink()
        cfg = Settings(state_dir=str(self.state))
        with patch.object(run.config, "load", return_value=cfg), patch.object(run, "execute") as execute, \
             self.assertRaises(SystemExit) as caught:
            run.main(self.cli(cfg, ("--dry-run",)))
        self.assertEqual(caught.exception.code, 3)
        execute.assert_not_called()

    def test_main_returns_access_exit_4_for_network_failure(self):
        cfg = Settings(state_dir=str(self.state))
        env = {"KIT_BINANCE_UM_API_KEY": KEY, "KIT_BINANCE_UM_API_SECRET": SECRET}
        with patch.dict(os.environ, env), patch.object(run.config, "load", return_value=cfg), \
             patch.object(gate, "Transport", return_value=self.http(error=TimeoutError())), \
             self.assertRaises(SystemExit) as caught:
            run.main(self.cli(cfg, ("--dry-run",)))
        self.assertEqual(caught.exception.code, 4)

    def test_loop_transport_failure_retries_until_due_margin(self):
        cfg = Settings(state_dir=str(self.state))
        env = {"KIT_BINANCE_UM_API_KEY": KEY, "KIT_BINANCE_UM_API_SECRET": SECRET}
        ex = MockExchange("binance_um")
        _, public = ex.bind(self.root, approved=False)
        with patch.dict(os.environ, env), patch.object(run.config, "load", return_value=cfg), \
             patch.object(run, "adapter", return_value=public), \
             patch.object(run, "next_run_ms", return_value=int((ex.t + 245) * 1000)), \
             patch.object(gate, "Transport", return_value=self.http(error=TimeoutError())), \
             patch.object(run.time, "sleep", side_effect=ex.sleep), self.assertRaises(SystemExit) as caught:
            run.main(self.cli(cfg, ("--loop", "--dry-run")))
        self.assertEqual(caught.exception.code, 4)
        self.assertEqual(ex.t, public.http.now())
        from live_mock import EPOCH
        self.assertEqual(ex.t - EPOCH, 185)
        self.assertEqual(len([r for r in self.requests if not r[2].endswith("/time")]), 5)

    def test_loop_retry_can_recover(self):
        original = self.http()
        send = original.send
        failures = [0]
        def flaky(*args):
            if not args[2].endswith("/time") and failures[0] < 3:
                failures[0] += 1
                raise TimeoutError()
            return send(*args)
        original.send = flaky
        with patch.object(gate.time, "sleep") as sleep:
            self.assertTrue(self.verify(http=original, retries=3))
        self.assertEqual(sleep.call_count, 3)

    def test_loop_rechecks_while_waiting_and_before_execution(self):
        ex = MockExchange("binance_um")
        cfg, venue = ex.bind(self.root)
        checks = []
        def access(*args, **kw):
            checks.append(ex.t)
            return True
        def stop_after_run(*args):
            cfg.stop_file("paper").write_text("operator stop")
        with patch.object(run.config, "load", return_value=cfg), patch.object(run, "adapter", return_value=venue), \
             patch.object(gate, "verify", side_effect=access), patch.object(run, "execute", side_effect=stop_after_run), \
             patch.object(run, "next_run_ms", return_value=int((ex.t + 125) * 1000)), \
             patch.object(run.time, "monotonic", side_effect=lambda: ex.t), patch.object(run.time, "sleep", side_effect=ex.sleep):
            self.assertEqual(run.main(self.cli(cfg, ("--loop",))), 1)
        self.assertGreaterEqual(len(checks), 3)
        self.assertTrue(all(b - a <= 61 for a, b in zip(checks, checks[1:])))

    def test_loop_refresh_failure_exits_before_execution(self):
        ex = MockExchange("binance_um")
        cfg, venue = ex.bind(self.root)
        start = ex.t
        def access(*args, **kw):
            if ex.t >= start + 60:
                raise SystemExit(4)
            return True
        with patch.object(run.config, "load", return_value=cfg), patch.object(run, "adapter", return_value=venue), \
             patch.object(gate, "verify", side_effect=access), patch.object(run, "execute") as execute, \
             patch.object(run, "next_run_ms", return_value=int((ex.t + 125) * 1000)), \
             patch.object(run.time, "monotonic", side_effect=lambda: ex.t), \
             patch.object(run.time, "sleep", side_effect=ex.sleep), self.assertRaises(SystemExit) as caught:
            run.main(self.cli(cfg, ("--loop",)))
        self.assertEqual(caught.exception.code, 4)
        execute.assert_not_called()

    def test_cache_binding_to_license_hash_credentials_and_venue(self):
        self.verify()
        cached = next(iter(gate.MEMORY_PASSES.values()))
        self.assertEqual(set(cached), {"venue", "checked_utc", "key_fp", "license_hash", "uid", "expires_utc"})
        self.assertFalse((self.state / "referral_ok.json").exists())
        self.assertEqual(cached["license_hash"], hashlib.sha256(self.license.read_bytes()).hexdigest())
        self.assertTrue(self.verify(http=self.http(error=TimeoutError()), now=NOW + timedelta(hours=1)))
        self.refuse(code=4, credentials=Credentials("another-key", SECRET), http=self.http(error=TimeoutError()))
        self.refuse(code=4, venue="bybit_linear", http=self.http("bybit_linear", error=TimeoutError()))
        records = [signed(v) for v in VENUES]
        records[0] = signed(uids=["12345"])
        self.write_license(records)
        self.refuse()
        self.assert_private(("another-key",))

    def test_cache_refresh_before_24_hours_and_never_extends_on_hit(self):
        self.verify()
        original = copy.deepcopy(gate.MEMORY_PASSES)
        self.assertTrue(self.verify(now=NOW + timedelta(seconds=86279), http=self.http(error=TimeoutError())))
        self.assertEqual(gate.MEMORY_PASSES, original)
        for age in (86280, 86400):
            self.refuse(code=4, now=NOW + timedelta(seconds=age), http=self.http(error=TimeoutError()))

    def test_cache_never_overrides_expired_or_tampered_license(self):
        self.write_license(signed(expires_utc="2026-11-09T00:00:01Z"))
        self.verify()
        self.refuse(now=NOW + timedelta(seconds=1))
        self.write_license(signed())
        self.verify()
        item = signed()
        item["holder"] = "modified-holder"
        self.write_license(item)
        self.refuse()

    def test_cache_malformed_future_or_extra_field_rechecks(self):
        self.verify()
        cache_key, cached = next(iter(gate.MEMORY_PASSES.items()))
        for changes in ({"checked_utc": "2026-11-09T00:00:01Z"}, {"checked_utc": "broken"},
                        {"key_fp": "bad"}, {"extra": "bad"}):
            gate.MEMORY_PASSES[cache_key] = dict(cached, **changes)
            self.refuse(code=4, http=self.http(error=TimeoutError()))

    def test_access_never_needs_a_writable_disk_cache(self):
        with patch.object(gate, "atomic", side_effect=OSError(KEY + SECRET + HOLDER)):
            self.assertTrue(self.verify())
        self.assertFalse((self.state / "referral_ok.json").exists())
        self.assert_private()

    def test_refusal_and_documents_share_exact_disclosures(self):
        commission = (
            "Binance: the publisher receives 10% of your spot trading fees and 5% of your futures trading fees, "
            "and you get 10% and 5% back as a fee discount (Binance referral settings as of November 2026; "
            "Binance can change them). Under Binance's rules the futures share and discount last one year "
            "from the day you open your futures account.\n\n"
            "Bybit: the publisher receives 20% of your net trading fees (Bybit raises it to 25% or 30% at its "
            "quarterly tiers) for 365 days after you register, up to Bybit's cap of 5,000 USD per quarter for "
            "the publisher. This link gives you no fee discount; Bybit may offer its own new-user bonuses "
            "(Bybit referral rules as of November 2026; Bybit can change them).\n\n"
            "This applies to every trade in that account, including orders this kit sends, so the publisher "
            "earns more when you trade more. broker_tag = off does not stop it.")
        availability = ("Binance and Bybit are available now.\n\nOKX: coming soon: the publisher is still "
                        "confirming OKX's referral rates; no license is issued for OKX yet.\n\nBitget: coming soon.")
        self.assertEqual(gate.COMMISSION, commission)
        self.assertEqual(gate.AVAILABILITY, availability)
        self.license.unlink()
        for country in ("South Korea", "the United States", "the United Kingdom"):
            self.assertIn(country, gate.RESIDENCY)
        for venue in VENUES:
            self.console.seek(0)
            self.console.truncate()
            self.refuse(venue=venue)
            for required in (commission, availability, gate.PRIVACY, gate.ONE_ACCOUNT, gate.RESIDENCY,
                             gate.POSITION_RISK, "If you have not been approved yet:"):
                self.assertIn(required, self.console.getvalue())
        for name in ("README.md", "docs/ACCESS.md", "docs/LIVE.md", "kit/live/disclosure.txt", "DISCLAIMER.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            for required in (commission, availability, gate.PRIVACY, gate.RESIDENCY):
                self.assertEqual(text.count(required), 1, name)

    def test_signup_links_and_refusal_coming_soon(self):
        links = {"binance_um": "https://www.binance.com/register?ref=NOAHEDGE",
                 "bybit_linear": "https://www.bybit.com/invite?ref=38PAR",
                 "okx_swap": "PENDING", "bitget_usdtm": "PENDING", "bitget_uta": "PENDING"}
        self.assertEqual(read_json(ROOT / "kit/live/referral_ids.json"), {"signup_links": links})
        self.license.unlink()
        for venue, link in links.items():
            self.console.seek(0)
            self.console.truncate()
            self.refuse(venue=venue)
            text = self.console.getvalue()
            self.assertIn("Signup link: " + (link if link != "PENDING" else "coming soon."), text)
            for other in set(links.values()) - {link, "PENDING"}:
                self.assertNotIn(other, text)
            self.assertNotIn("PENDING", text)
        for name in ("README.md", "docs/ACCESS.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            for link in set(links.values()) - {"PENDING"}:
                self.assertIn(link, text, name)

    def test_no_signup_address_of_an_exchange_without_licenses(self):
        # Nobody should sign up at an exchange for which no license is given.
        rule = re.compile(r"(?:okx|bitget)\.\w+/(?!synthetic-)[^\s\"'<>)]*(?:join|regist|sign-?up|invite|referral|partner|[?&](?:ref|channel\w*|clacct)=)", re.I)
        for planted in ("https://www.okx." "com/join/ABC", "https://www.bitget." "com/x/register?a=1", "https://okx." "com/?channelid=1"):
            self.assertRegex(planted, rule)
        for path in ROOT.rglob("*"):
            if path.is_file() and path.suffix not in (".png", ".ico"):
                self.assertIsNone(rule.search(path.read_text(encoding="utf-8")), str(path))
        for name in ("README.md", "docs/ACCESS.md"):
            self.assertIn("OKX: coming soon", (ROOT / name).read_text(encoding="utf-8"))

    def test_broker_tag_sentence_is_true(self):
        self.assertEqual([broker_id(v) for v in VENUES], [""] * len(VENUES))  # no ID set: test_live_broker_tag shows that nothing is sent then
        for name in ("README.md", "docs/LIVE.md", "docs/dev/LIVE_DESIGN.md", "kit/live/disclosure.txt"):
            text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
            self.assertIn("No broker ID is set in this version, so orders carry no broker tag.", text, name)
            self.assertNotIn("egal review", text, name)

    def test_holder_boundaries_and_legacy_schema_refused(self):
        for alias in ("Z", "A" * 39, "user-2026"):
            self.write_license(signed(holder=alias))
            self.assertTrue(self.verify())
            gate.MEMORY_PASSES.clear()
            self.refuse(http=self.http(uid="12345"))
            self.assert_private((alias,))
        item = signed()
        item["github"] = item.pop("holder")
        self.write_license(item)
        self.refuse()
        self.assert_private()

    def test_module_hash_includes_gate_and_access_files(self):
        original = Path.read_bytes
        baseline = engine.module_hash()
        for target_path in (ROOT / "kit/gate.py", ROOT / "kit/access/public_key.json"):
            def changed(path):
                return original(path) + (b" altered" if path == target_path else b"")
            with patch.object(Path, "read_bytes", changed):
                self.assertNotEqual(engine.module_hash(), baseline)
        self.assertFalse((ROOT / "kit/access/allowlist.json").exists())

    def test_direct_private_adapter_calls_require_exact_production_approval(self):
        from kit.live.config import number as D
        for name in VENUES:
            with self.subTest(venue=name):
                ex = MockExchange(name)
                cfg, venue = ex.bind(self.root / name, approved=False)
                venue.credentials = self.credentials
                order = Order(ex.symbol("ETH"), "BUY", D(1), False, 3, "N", D(100), client_id="KACCESS")
                operations = [venue.account, lambda: venue.place(order)]
                if name == "binance_um":
                    operations.append(lambda: venue.validate(order))
                for operation in operations:
                    with self.assertRaisesRegex(VenueError, "access check required"):
                        operation()
                self.assertFalse(ex.requests)
                self.verify(name, mode="dry")
                for operation in operations:
                    operation()
                venue.credentials = Credentials(KEY + "-other", SECRET, PHRASE)
                for operation in operations:
                    with self.assertRaisesRegex(VenueError, "access check required"):
                        operation()

    def test_paper_and_demo_approvals_do_not_authorize_production(self):
        from kit.live.config import number as D
        from kit.live.paper import PaperVenue
        for name in VENUES:
            ex = MockExchange(name)
            cfg, venue = ex.bind(self.root / name, approved=False)
            venue.credentials = self.credentials
            paper = PaperVenue(venue, cfg)
            order = Order(ex.symbol("ETH"), "BUY", D(1), False, 3, "N", D(100), client_id="KPAPER")
            with self.assertRaisesRegex(VenueError, "access check required"):
                paper.place(order)
            self.verify(name, mode="paper")
            paper.instruments()
            paper.marks()
            paper.account()
            self.assertEqual(paper.place(order).state, "filled")
            with self.assertRaisesRegex(VenueError, "access check required"):
                venue.account()
            if name not in ("bitget_usdtm", "bitget_uta"):
                _, demo = ex.bind(self.root / (name + "demo"), approved=False, environment="demo")
                PAPER_APPROVED.clear()
                with self.assertRaisesRegex(VenueError, "access check required"):
                    demo.account()
                self.verify(name, mode="demo")
                demo.account()
                with self.assertRaisesRegex(VenueError, "access check required"):
                    venue.account()

    def test_engine_production_is_taken_from_adapter_despite_config(self):
        for mode in ("dry", "paper"):
            ex = MockExchange("binance_um")
            cfg, venue = ex.bind(self.root / mode, approved=False)
            cfg.environment = "demo"
            venue.credentials = self.credentials
            with patch.object(gate, "Transport", return_value=self.http()):
                Engine(cfg, venue, mode)
            self.assertTrue(venue.production)
            venue.account()
            self.assertFalse(PAPER_APPROVED)

    def test_demo_flags_cannot_turn_production_hosts_into_demo(self):
        for name in ("binance_um", "bybit_linear", "okx_swap"):
            ex = MockExchange(name)
            cfg, venue = ex.bind(self.root / name, approved=False,
                                 host="my.okx.com" if name == "okx_swap" else "")
            venue.demo = True
            venue.http.environment = "demo"
            venue.credentials = self.credentials
            self.verify(name, mode="demo")
            self.assertTrue(venue.production)
            with self.assertRaisesRegex(VenueError, "access check required"):
                venue.account()

        ex = MockExchange("okx_swap")
        cfg, venue = ex.bind(self.root / "override", approved=False)
        venue.demo = True
        self.assertFalse(venue.production)
        with self.assertRaisesRegex(VenueError, "access check required"):
            venue.request("GET", "/api/v5/account/config", private=True, host="my.okx.com")
        self.assertFalse(ex.requests)

    def test_loop_verification_recovers_after_minute_retries(self):
        ex = MockExchange("binance_um")
        cfg, venue = ex.bind(self.root, approved=False)
        start, attempts = ex.t, []
        def access(*args, **kw):
            attempts.append(ex.t - start)
            if ex.t < start + 120:
                raise SystemExit(4)
            return True
        def stop_after_run(*args):
            cfg.stop_file("paper").write_text("operator stop")
        with patch.object(run.config, "load", return_value=cfg), patch.object(run, "adapter", return_value=venue), \
             patch.object(gate, "verify", side_effect=access), patch.object(run, "execute", side_effect=stop_after_run) as execute, \
             patch.object(run, "next_run_ms", return_value=int((start + 245) * 1000)), \
             patch.object(run.time, "monotonic", side_effect=lambda: ex.t), \
             patch.object(run.time, "sleep", side_effect=ex.sleep):
            self.assertEqual(run.main(self.cli(cfg, ("--loop",))), 1)
        self.assertEqual(attempts[:3], [0, 60, 120])
        execute.assert_called_once()

    def test_loop_stop_remains_responsive_during_verification_failure(self):
        ex = MockExchange("binance_um")
        cfg, venue = ex.bind(self.root, approved=False)
        start = ex.t
        def sleep(seconds):
            ex.sleep(seconds)
            if ex.t >= start + 5:
                cfg.stop_file("paper").write_text("operator stop")
        with patch.object(run.config, "load", return_value=cfg), patch.object(run, "adapter", return_value=venue), \
             patch.object(gate, "verify", side_effect=SystemExit(4)), patch.object(run, "execute") as execute, \
             patch.object(run, "next_run_ms", return_value=int((start + 245) * 1000)), \
             patch.object(run.time, "sleep", side_effect=sleep):
            self.assertEqual(run.main(self.cli(cfg, ("--loop",))), 1)
        execute.assert_not_called()
        self.assertLessEqual(ex.t - start, 6)

    def test_production_cache_is_memory_only_and_process_restart_rechecks(self):
        for mode in ("dry", "live"):
            with self.subTest(mode=mode):
                gate.MEMORY_PASSES.clear()
                path = self.state / "referral_ok.json"
                atomic(path, {"forged": "old disk pass"})
                original = path.read_bytes()
                self.refuse(code=4, mode=mode, http=self.http(error=TimeoutError()))
                with patch.object(gate, "read_json", side_effect=AssertionError("disk cache read")), \
                     patch.object(gate, "atomic", side_effect=AssertionError("disk cache write")):
                    self.assertTrue(self.verify(mode=mode))
                    self.assertTrue(self.verify(mode=mode, now=NOW + timedelta(seconds=86279),
                                                http=self.http(error=TimeoutError())))
                self.assertEqual(path.read_bytes(), original)
                self.refuse(code=4, mode=mode, now=NOW + timedelta(seconds=86280), http=self.http(error=TimeoutError()))
                gate.MEMORY_PASSES.clear()
                self.refuse(code=4, mode=mode, http=self.http(error=TimeoutError()))

    def test_production_memory_pass_binds_license_venue_and_all_credentials(self):
        self.verify(mode="dry")
        self.refuse(code=4, mode="live", credentials=Credentials(KEY, SECRET + "-other", PHRASE), http=self.http(error=TimeoutError()))
        self.refuse(code=4, mode="dry", venue="okx_swap", http=self.http("okx_swap", error=TimeoutError()))
        self.write_license(signed(holder="another-holder"))
        self.refuse(code=4, mode="dry", http=self.http(error=TimeoutError()))

    def test_forged_disk_pass_never_authorizes_any_mode_or_process_restart(self):
        for mode in ("dry", "live"):
            gate.MEMORY_PASSES.clear()
            forged = dict(venue="binance_um", checked_utc=NOW.strftime("%Y-%m-%dT%H:%M:%SZ"),
                          key_fp=credential_fingerprint(self.credentials),
                          license_hash=hashlib.sha256(self.license.read_bytes()).hexdigest())
            path = self.state / "referral_ok.json"
            atomic(path, forged)
            before = path.read_bytes()
            self.refuse(mode=mode, http=self.http(uid="12345"))
            self.assertTrue(self.verify(mode=mode))
            self.assertTrue(self.verify(mode=mode, http=self.http(error=TimeoutError())))
            self.assertEqual(path.read_bytes(), before)
            gate.MEMORY_PASSES.clear()
            self.refuse(code=4, mode=mode, http=self.http(error=TimeoutError()))

    def test_account_lock_blocks_other_state_and_mode_before_account_or_plan(self):
        ex = MockExchange("binance_um")
        cfg, venue = ex.bind(self.root / "first")
        other_cfg, other = ex.bind(self.root / "second")
        Path(other_cfg.state_dir).mkdir()
        (Path(other_cfg.state_dir) / "LIVE_CONFIRM.txt").write_text(other_cfg.confirmation())
        venue.credentials = other.credentials = self.credentials
        with patch.object(gate, "Transport", return_value=self.http()):
            first = Engine(cfg, venue, "dry")
            second = Engine(other_cfg, other, "live")
        with first.account_lock():
            lockfiles = list((Path.home() / ".noahedge/locks").glob("*.lock"))
            self.assertEqual(len(lockfiles), 1)
            self.assertNotIn(UID, lockfiles[0].name)
            with patch.object(other, "account") as account, patch.object(engine.plan, "build") as planner:
                with self.assertRaisesRegex(Stop, "another run holds this account lock"):
                    second.run(target({}))
                with self.assertRaisesRegex(Stop, "another run holds this account lock"):
                    second.clear_pending("KTEST", True)
                args = self.args(live=True)
                with patch.object(keys, "load", return_value=self.credentials), patch.object(gate, "Transport", return_value=self.http()):
                    with self.assertRaisesRegex(Stop, "another run holds this account lock"):
                        run.execute(args, other_cfg, other)
                account.assert_not_called()
                planner.assert_not_called()
            # A separate verified UID and a separate environment do not collide.
            second.account_uid = CHILD
            with second.account_lock():
                pass
            second.account_uid = UID
            second.account_environment = "demo"
            with second.account_lock():
                pass
        self.assertFalse(lockfiles[0].exists())
        second.account_environment = "production"
        with self.assertRaisesRegex(RuntimeError, "planning failed"):
            with second.account_lock():
                raise RuntimeError("planning failed")
        with second.account_lock():
            pass
        self.assertFalse(list((Path.home() / ".noahedge/locks").glob("*.lock")))

    def test_engine_records_utc_start_and_releases_account_lock_after_run(self):
        ex = MockExchange("binance_um")
        cfg, venue = ex.bind(self.root / "timestamp")
        venue.credentials = self.credentials
        with patch.object(gate, "Transport", return_value=self.http()):
            instance = Engine(cfg, venue, "dry")
        instance.run(target({}))
        events = [json.loads(line) for line in instance.log_path.read_text().splitlines()]
        stamp = next(e["started_utc"] for e in events if e["event"] == "start")
        self.assertEqual(datetime.fromisoformat(stamp).utcoffset().total_seconds(), 0)
        self.assertFalse(list((Path.home() / ".noahedge/locks").glob("*.lock")))

    def test_subaccounts_need_listed_uid_and_matching_parent_on_every_venue(self):
        fields = {"bybit_linear": ("parentUid", "userID"), "okx_swap": ("mainUid", "uid"),
                  "bitget_usdtm": ("parentId", "userId"), "bitget_uta": ("parentId", "userId")}
        for name, (parent_field, uid_field) in fields.items():
            for parent in (None, "11111", UID, int(UID)):
                with self.subTest(venue=name, parent=parent):
                    self.write_license(signed(name))
                    account = {uid_field: CHILD}
                    if parent is not None:
                        account[parent_field] = parent
                    body = ({"retCode": 0, "result": account} if name == "bybit_linear" else
                            {"code": "0", "data": [account]} if name == "okx_swap" else
                            {"code": "00000", "data": account})
                    gate.MEMORY_PASSES.clear()
                    if parent in (UID, int(UID)):
                        self.assertTrue(self.verify(name, http=self.http(name, response=body)))
                    else:
                        self.refuse(venue=name, http=self.http(name, response=body))
            self.write_license(signed(name, uids=[UID]))
            self.refuse(venue=name, http=self.http(name, response=body))

    def test_all_record_signatures_checked_but_irrelevant_dates_and_venues_skipped(self):
        old = signed("bybit_linear", expires_utc="2026-11-08T23:59:59Z")
        future = signed(issued_utc="2026-11-10T00:00:00Z")
        expired = signed(expires_utc="2026-11-08T23:59:59Z")
        for item in (old, future, expired):
            self.write_license([item, signed()])
            self.assertTrue(self.verify())
            item = dict(item, sig="!bad!")
            self.write_license([signed(), item])
            self.refuse()
        self.write_license(expired)
        self.refuse()
        self.assertIn("refused: expired.", self.console.getvalue())
        self.write_license(future)
        self.refuse()
        self.assertIn("refused: not covered.", self.console.getvalue())

    def test_cached_record_cannot_be_replaced_by_another_current_record(self):
        self.write_license([signed(expires_utc="2026-11-09T00:00:01Z"),
                            signed(uids=["12345"], issued_utc="2026-11-09T00:00:01Z")])
        for mode in ("dry", "live"):
            self.assertTrue(self.verify(mode=mode))
            self.refuse(mode=mode, now=NOW + timedelta(seconds=1))

    def test_expiry_notice_is_for_matched_record_and_has_no_identity(self):
        for mode in ("dry", "live"):
            self.write_license(signed(expires_utc="2026-11-23T00:00:00Z"))
            self.console.seek(0)
            self.console.truncate()
            self.verify(mode=mode)
            self.assertEqual(self.console.getvalue(), "License expires: 2026-11-23T00:00:00Z (UTC)\n")
            self.verify(mode=mode, http=self.http(error=TimeoutError()))
            self.assert_private()

    def test_process_approvals_expire_without_another_verify(self):
        from kit.live.common import require_access
        for mode in ("paper", "dry"):
            with patch.object(gate.time, "monotonic", return_value=10):
                self.verify(mode=mode)
            with patch.object(gate.time, "monotonic", return_value=86289):
                require_access("binance_um", self.credentials, paper=mode == "paper")
            with patch.object(gate.time, "monotonic", return_value=86290):
                with self.assertRaisesRegex(VenueError, "access check required"):
                    require_access("binance_um", self.credentials, paper=mode == "paper")

    def test_refusal_redacts_only_reason_and_reads_links_from_json(self):
        self.license.unlink()
        credentials = Credentials("a", "e", "i")
        original = gate.read_json
        def configured(path, *args):
            if Path(path).name == "referral_ids.json":
                return {"signup_links": {"okx_swap": "https://www.okx.com/synthetic-signup"}}
            return original(path, *args)
        with patch.object(gate, "read_json", side_effect=configured):
            self.refuse(venue="okx_swap", credentials=credentials)
        text = self.console.getvalue()
        self.assertIn("Signup link: https://www.okx.com/synthetic-signup", text)
        for template in (gate.ONE_ACCOUNT, gate.COMMISSION, gate.PRIVACY, gate.POSITION_RISK):
            self.assertIn(template, text)

    def test_429_is_never_retried_even_with_retry_after(self):
        for on_clock in (False, True):
            http = self.http(status=429, response={"code": -1003, "msg": "rate limited"})
            if on_clock:
                http.send = lambda *args: (429, {"Retry-After": "120"}, {"code": -1003})
            with patch.object(gate.time, "sleep") as sleep:
                self.refuse(code=4, http=http, retries=3)
            sleep.assert_not_called()
            self.assertEqual(len(http.records), 1 if on_clock else 2)

    def test_gate_clock_500_for_trading(self):
        for mode in ("dry", "live"):
            self.refuse(code=4, mode=mode, http=self.http(offset=501))
        ex = MockExchange("binance_um")
        cfg, venue = ex.bind(self.root / "clock", approved=False)
        venue.credentials = self.credentials
        with patch.object(gate, "Transport", return_value=self.http()):
            eng = Engine(cfg, venue, "dry")
        ex.offset = 501
        with self.assertRaisesRegex(ValueError, "clock offset"):
            eng.clock()

    def test_public_and_user_document_contracts(self):
        how = ("Paper and Demo need no license. Dry run and Live do. How access works: open a NEW Binance or Bybit account through the publisher's link below, "
               "make one trade of any size (spot is fine; there is no minimum volume), then send your details. "
               "The kit itself costs nothing. Signing up does not automatically grant a license. The link pays "
               "the publisher part of your fees whether or not your request is approved, and can keep paying "
               "after access ends, subject to the venue limits below.")
        risk = ("The order module has placed orders only on the demo sites of Binance (open, close, Basis, Close hedge) and Bybit "
                "(open, close), with fake money, first on 2026-11-09, most recently in December 2026. It has not traded real money on any exchange.")
        affiliation = "Independent software. Not affiliated with, endorsed or sponsored by Binance, Bybit, OKX or Bitget."
        alert = ("Alert on any non-zero exit code: 1 = run refused or stopped (check the STOP file and logs), "
                 "3 = not allowed, 4 = could not verify. In every case nothing manages your positions until you fix it.")
        duration = ("Licenses last one year. The end date is the expires_utc field in your license file (UTC). "
                    "Ask for renewal at least two weeks before; renewal needs no further trading.")
        retention = ("The exchange, UIDs, Binance sub-account membership proof, holder alias, country and contact "
                     "address you send are kept only while your access lasts and deleted within 30 days after it ends, "
                     "or sooner on request.")
        sharing = ("You may share the unmodified kit. Each person who runs Dry run or Live needs their own license. Do not "
                   "share your license file. Copies with the access check removed are not allowed (see LICENSE.txt).")
        request = ("Send the exchange, main-account UID, any sub-account UIDs you trade from, a holder alias, "
                   "the country you live in and a contact address for receiving the license file to noahedgebooks@gmail.com. For Binance "
                   "sub-accounts, also send proof that each sub-account belongs to the main account, for example "
                   "a screenshot of the sub-account list. Never send API credentials or post these details in "
                   "public issues or discussions.")
        alias = ("The holder alias is a short name you choose, matching [A-Za-z0-9-]{1,39}, used only to identify "
                 "the license in support. The kit never prints it.")
        strategy = ("The kit has one built-in strategy, Basis (BTC/ETH carry, docs/BASIS.md); you can also run your own "
                    "targets. Nothing in it promises a profit.")
        readonly = ("Create an API key with read permission only (on Binance: API Management, tick only Enable Reading, "
                    "restrict it to your IP). The kit does not check this key's permissions; never give it trading "
                    "or withdrawal rights.")
        official = ("Get the kit only from https://github.com/noahedgebooks/crypto-futures-order-kit. The kit handles your "
                    "exchange API keys, so a copy from anywhere else, especially one with the access check removed, may have "
                    "been changed to steal keys or place orders you did not ask for. Never enable withdrawals on a key you "
                    "give to trading software. If you find such a copy, please tell noahedgebooks@gmail.com.")
        legal = "LICENSE.txt (the legal terms) still needs updating before public release; your license file is not affected."
        names = ("README.md", "docs/ACCESS.md", "docs/LIVE.md", "DISCLAIMER.md", "kit/live/disclosure.txt")
        texts = {name: (ROOT / name).read_text(encoding="utf-8") for name in names}
        for name, text in texts.items():
            for required in (affiliation, alert):
                self.assertIn(required, text, name)
            self.assertNotIn(legal, text, name)  # LICENSE.txt is the release text now; the pending line must not return
            self.assertNotRegex(text, r"[Aa]lert on exit codes 3")
        for name in ("README.md", "docs/ACCESS.md"):
            for required in (how, duration, retention, sharing, request, alias, strategy, readonly, official, gate.ONE_ACCOUNT):
                self.assertIn(required, texts[name], name)
            for required in ("uids[0]", "parentUid", "mainUid", "parentId", "screenshot", "referred MAIN"):
                self.assertIn(required, texts[name], name)
        who = texts["README.md"].split("## Who can use this kit\n\n", 1)[1].split("## Technical details", 1)[0]
        self.assertTrue(who.startswith("Anyone may download the kit, read it and share unmodified copies. " + gate.RESIDENCY + "\n\n" + how))
        for required in (risk, alert, gate.POSITION_RISK, sharing, request, retention, duration,
                         gate.COMMISSION, gate.PRIVACY, affiliation):
            self.assertIn(required, who)
        page = (ROOT / "kit/app/static/index.html").read_text(encoding="utf-8")
        self.assertIn(risk, page)
        intro = texts["README.md"].split("## Start on Windows", 1)[0]
        self.assertTrue(intro.startswith("# Noah Edge Crypto Futures Order Kit\n\nA Windows program that places your own futures orders"))
        for fact in ("does not pick trades for you", "no performance numbers", "South Korea, the United States or the United Kingdom", "(usually 18)",
                     "personal license", "AI coding tools", "Nobody outside has checked its security", "not signed", "SHA-256",
                     "You can lose more than you put in.", "(docs/images/window.png)"):
            self.assertIn(fact, intro)
        # Running the kit is not open to everybody, practice included.
        self.assertIn("Paper and Demo included", gate.RESIDENCY)
        terms = " ".join((ROOT / "LICENSE.txt").read_text(encoding="utf-8").split())
        self.assertIn("Anyone may download the kit, read it and share unmodified copies. Running it, Paper and Demo included, is only for people who do not "
                      "live in South Korea, the United States or the United Kingdom, who live where the exchange offers its service, and who have reached "
                      "that exchange's minimum age.", terms)
        self.assertNotRegex(terms, "Anthropic|OpenAI")
        for path in ROOT.rglob("*.md"):  # the publisher's internal notes are not part of the kit
            self.assertNotRegex(path.read_text(encoding="utf-8"), "DECISIONS|[Tt]he owner's|only on the Binance and Bybit demo exchanges", path.name)
        for name in ("docs/APP.md", "docs/USER_GUIDE.md"):
            opening = " ".join((ROOT / name).read_text(encoding="utf-8").split("\n## ", 1)[0].split())
            self.assertRegex(opening, "South Korea, the United States or the United Kingdom.*Paper and Demo", name)
        self.assertIn('id="home-residency"', page.split('id="home"', 1)[1].split("</section>", 1)[0])
        self.assertFalse((ROOT / "docs/public").exists())
        for path in [ROOT / "README.md", ROOT / "DISCLAIMER.md", ROOT / "kit/gate.py",
                     ROOT / "kit/live/disclosure.txt"] + list((ROOT / "docs").rglob("*.md")):
            text = path.read_text(encoding="utf-8").lower()
            for stale in ("private repository", "invite-only", "invitation", "invited users", "github username",
                          "github name", "repository access", "public_readme.md", "advertise", "share the referral"):
                self.assertNotIn(stale, text, str(path))
        summary = texts["docs/ACCESS.md"].split("## Request access", 1)[0]
        self.assertIn("For Dry run and Live you need", summary)
        self.assertIn("every Dry run and Live run", summary)
        self.assertIn("Every Dry run and Live run checks the account UID", summary)
        for name in list(texts) + ["docs/APP.md", "docs/USER_GUIDE.md", "docs/BASIS.md"]:  # nothing may tell a practice user to get a license
            text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
            for stale in ("Every run checks the account UID", "Every run requires", "requires a personal signed license. Follow",
                          "Paper needs a separate", "Paper/demo", "Paper still needs", "will not run at all"):
                self.assertNotIn(stale, text, name)
        self.assertIn("no disk file grants access", summary)
        self.assertNotIn("VERIFY", summary)
        self.assertNotIn("referral check", texts["docs/LIVE.md"].lower())
        self.assertNotIn("referral verification", texts["docs/LIVE.md"].lower())
        self.assertIn("`holder`", texts["docs/ACCESS.md"])
        self.assertNotIn('"github"', (ROOT / "kit/gate.py").read_text())

    def test_shipped_public_key_is_not_test_key_and_no_override_switch(self):
        public = read_json(ROOT / "kit/access/public_key.json")
        self.assertNotEqual(public["n_hex"], TEST_KEY["n_hex"])
        source = (ROOT / "kit/gate.py").read_text()
        self.assertNotIn("d_hex", source)
        self.assertNotIn("KIT_PUBLIC_KEY", source)
        self.assertNotIn("license_test_key", source)


def main():
    result = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromTestCase(ReferralGateTests))
    print("Referral gate offline: %d tests, %d failures, %d errors" %
          (result.testsRun, len(result.failures), len(result.errors)))
    assert result.wasSuccessful(), "referral gate offline suite failed"


if __name__ == "__main__":
    main()
