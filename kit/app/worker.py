"""Short-lived gate/adapter reads. Credentials arrive only through the environment."""
import contextlib
import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from kit import gate
from kit.live import config, keys, plan, run
from kit.live.common import Account, bool_flag
from kit.live.http import Transport


def license_info(venue):
    try:
        records, _ = gate.licenses(venue, datetime.now(timezone.utc))
    except gate.AccessError as error:
        if str(error) != "expired":
            raise
        # To display an expired end date, revalidate through the same gate at issuance.
        import os
        path = Path(os.environ["KIT_LICENSE_FILE"]) if os.environ.get("KIT_LICENSE_FILE") else Path.home() / ".noahedge/license.json"
        raw = json.loads(path.read_bytes(), object_pairs_hook=gate.unique_object)
        for item in raw if isinstance(raw, list) else [raw]:
            if item.get("venue") == venue:
                instant = datetime.strptime(item["issued_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                records, _ = gate.licenses(venue, instant)
                return dict(status="expired", expiry=max(r["expires_utc"] for r in records),
                            uid_count=len({u for r in records for u in r["uids"]}), error="License expired")
        raise
    return dict(status="valid", expiry=max(r["expires_utc"] for r in records),
                uid_count=len({u for r in records for u in r["uids"]}),
                account="Not checked; every run verifies the account")


def connection(cfg, slot):
    if slot == "demo":
        # No license and no account number here: the demo key goes to the demo host only.
        gate.verify(cfg.venue, None, cfg.state_dir, mode="demo")
        demo = config.Settings(venue=cfg.venue, environment="demo", state_dir=cfg.state_dir)
        adapter = run.adapter(demo, keys.load(cfg.venue, cfg.state_dir, environment="demo"))
        adapter.http.sync(adapter, cfg.max_clock_offset_ms)
        account = adapter.account()
        return dict(warning="Demo needs no license. "
                    + ("Withdrawal permission is enabled or unverified; the default rail refuses orders."
                       if account.withdraw is not False else "Demo account read succeeded."))
    credentials = keys.load(cfg.venue, cfg.state_dir, environment="verify" if slot == "verify" else "production")
    http = Transport(cfg.venue)
    uid, _ = gate.own_uid(cfg.venue, credentials, http)
    warning = "Connection reads do not grant access. Every run checks the signed license and account."
    if slot == "trading":
        # Reuse the adapters' signed permission-read contracts without granting order approval.
        signer = gate.UID_ENDPOINTS[cfg.venue][2](http, credentials)
        host, path = (("api.binance.com", "/sapi/v1/account/apiRestrictions") if cfg.venue == "binance_um"
                      else (http.host, "/v5/user/query-api"))
        body, headers, query = signer.sign("GET", path, {}, True)
        response = http.request("GET", host, path, query, body, headers)
        withdraw = None
        if cfg.venue == "binance_um" and "enableWithdrawals" in response:
            withdraw = any(bool_flag(response[k]) for k in
                           ("enableWithdrawals", "enableInternalTransfer", "permitsUniversalTransfer") if k in response)
        elif cfg.venue == "bybit_linear" and response.get("retCode") == 0:
            permissions = response.get("result", {}).get("permissions")
            if isinstance(permissions, dict) and "Wallet" in permissions:
                withdraw = any("withdraw" in str(x).lower() or "submembertransfer" in str(x).lower()
                               for values in permissions.values() for x in values)
        if withdraw is not False:
            warning = "WARNING: withdrawal permission (or a fund-transfer permission) is enabled or cannot be verified. The default safety rail refuses this key. Never enable withdrawals or transfers."
        elif cfg.venue == "binance_um" and response.get("ipRestrict") in (False, "false", 0):
            warning += " This key is not limited to your IP address."
    account = "not checked"
    try:
        gate.verify(cfg.venue, credentials, cfg.state_dir, mode="dry", host=cfg.host)
        account = "verified"
    except SystemExit as error:
        # A pre-license connection test still returns its UID for the user's access request.
        try:
            gate.licenses(cfg.venue, datetime.now(timezone.utc))
            account = "wrong account" if error.code == 3 else "could not verify"
        except gate.AccessError:
            account = "license needed"
    return dict(uid=str(uid), warning=warning, account=account)


def main(argv=None):
    action, venue, slot, ini = sys.argv[1:] if argv is None else argv
    result = {}
    # Gate refusal text is intentionally not forwarded (it can contain private license context).
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            if action == "license":
                result = license_info(venue)
            else:
                cfg = config.load(ini)
                if action == "connection":
                    result = connection(cfg, slot)
                elif action == "targets":
                    gate.verify(cfg.venue, None, cfg.state_dir, mode="paper", host=cfg.host)
                    adapter = run.adapter(cfg)
                    instruments, marks = adapter.instruments(), adapter.marks()
                    targets = json.loads(Path(ini).with_name("targets.json").read_text(encoding="utf-8"))
                    unknown = []
                    for symbol, weight in targets["weights"].items():
                        try:
                            preview = plan.build({symbol: weight}, Account(cfg.paper_equity_usdt), instruments, marks, cfg)
                            unknown.extend(s["symbol"] for s in preview["skips"] if s["reason"] == "unmapped symbol")
                        except ValueError as error:
                            if str(error).startswith("non-zero target cannot be mapped"):
                                unknown.append(symbol)
                            else:
                                raise
                    if not unknown:
                        plan.build(targets["weights"], Account(cfg.paper_equity_usdt), instruments, marks, cfg)
                    result = dict(unknown=unknown, message="Exchange symbol mapping checked. "
                                  + ("Resolve unknown symbols before running. " if unknown else "")
                                  + "The run repeats all account and execution checks.")
                else:
                    raise ValueError()
    except gate.AccessError as error:
        result = dict(status=str(error), error="License refused: " + str(error))
    except SystemExit as error:
        result = dict(error="Access not allowed" if error.code == 3 else "Could not verify access; check license, keys, connection and clock")
    except Exception:
        result = dict(error="Check saved keys, permissions, license, settings, connection and clock; no orders were sent by this check")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
