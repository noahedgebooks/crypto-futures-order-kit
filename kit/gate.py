"""Personal signed licenses for dry run and live; paper and demo need none."""
import base64
import hashlib
import hmac
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, quote_plus
from .resources import resource_path

from .live.binance_um import BinanceUM
from .live.bitget_usdtm import BitgetUSDTM
from .live.bitget_uta import BitgetUTA, API as BitgetUTA_API
from .live.bybit_linear import BybitLinear
from .live.okx_swap import OKXSwap
from .live.common import APPROVED, PAPER_APPROVED, VenueError, atomic, read_json, credential_fingerprint
from .live.http import Transport

PUBLIC_KEY = read_json(resource_path("kit/access/public_key.json"))
MEMORY_PASSES = {}
UID_ENDPOINTS = {
    "binance_um": ("api.binance.com", "/api/v3/account", BinanceUM, {"omitZeroBalances": True}, (), ("uid",), None, None),
    "bybit_linear": ("api.bybit.com", "/v5/user/query-api", BybitLinear, {}, ("result",), ("userID",), "retCode", 0),
    "okx_swap": ("www.okx.com", "/api/v5/account/config", OKXSwap, {}, ("data", 0), ("uid",), "code", "0"),
    "bitget_usdtm": ("api.bitget.com", "/api/v2/spot/account/info", BitgetUSDTM, {}, ("data",), ("userId",), "code", "00000"),
    "bitget_uta": ("api.bitget.com", "/api/v3/" + BitgetUTA_API["uid"]["path"], BitgetUTA, {},
                   ("data",), BitgetUTA_API["uid"]["fields"], "code", "00000"),
}
COMMISSION = ("Binance: the publisher receives 10% of your spot trading fees and 5% of your futures trading fees, and you get 10% and 5% back as a fee discount (Binance referral settings as of November 2026; Binance can change them). Under Binance's rules the futures share and discount last one year from the day you open your futures account.\n\n"
              "Bybit: the publisher receives 20% of your net trading fees (Bybit raises it to 25% or 30% at its quarterly tiers) for 365 days after you register, up to Bybit's cap of 5,000 USD per quarter for the publisher. This link gives you no fee discount; Bybit may offer its own new-user bonuses (Bybit referral rules as of November 2026; Bybit can change them).\n\n"
              'This applies to every trade in that account, including orders this kit sends, so the publisher earns more when you trade more. broker_tag = off does not stop it.')
AVAILABILITY = "Binance and Bybit are available now.\n\nOKX: coming soon: the publisher is still confirming OKX's referral rates; no license is issued for OKX yet.\n\nBitget: coming soon."
PRIVACY = "The program itself sends nothing to the publisher: no telemetry, no account or trade data; the program talks only to the API hosts of the exchanges. Separately, the exchange's referral program shows the publisher that your account signed up through the link and the fees it pays the publisher from your trades. The publisher uses this to check your request and to receive its commission. The Windows window uses Microsoft Edge WebView2, which follows your Windows diagnostic and SmartScreen settings and may contact Microsoft; the kit itself adds no telemetry."
ONE_ACCOUNT = "If you already have an account on the exchange you choose, do not open a second one. Exchanges allow one verified account per person. Choose an exchange where you have no account yet."
RESIDENCY = "You cannot use the referral links or run this kit, Paper and Demo included, if you live in South Korea, the United States or the United Kingdom, anywhere the exchange does not serve, or if you are under the exchange's minimum age (usually 18). Check your local rules."
POSITION_RISK = "If the access check fails or your access ends, the kit will not run Dry run or Live. It will not close or change positions it opened. Be ready to close them yourself in the exchange app or website."
NETWORK_MESSAGE = "network verification failed; check the connection, firewall and clock"


class AccessError(ValueError):
    """A safe reason for refusing an unsigned or ineligible account."""


class VerificationError(AccessError):
    """Access could not be checked, rather than being denied."""


class TransportError(VerificationError):
    """A transient transport or clock failure eligible for bounded retries."""


def redact(text, values):
    forms = set()
    for value in values:
        if value:
            value = str(value)
            forms.update((value, json.dumps(value)[1:-1], quote(value, safe=""), quote_plus(value)))
    if forms:
        text = re.sub("|".join(re.escape(v) for v in sorted(forms, key=len, reverse=True)), "<redacted>", text)
    return text


def exchange_error(response, credentials, private=()):
    data = response if isinstance(response, dict) else {}
    code = data.get("code", data.get("retCode", "missing"))
    code = str(code) if type(code) in (int, str) else "invalid"
    if not re.fullmatch(r"-?[0-9]{1,10}", code):
        code = "missing" if code == "missing" else "invalid"
    message = data.get("msg", data.get("retMsg", "unexpected response body"))
    if not isinstance(message, str):
        message = "unexpected response body"
    message = redact(message, (credentials.identity, credentials.signing, credentials.phrase) + tuple(private))
    # An exchange can echo an otherwise unknown UID in an error message.
    message = re.sub(r"[0-9]+", "<redacted>", message)
    message = " ".join("".join(c if 32 <= ord(c) <= 126 else " " for c in message).split())[:200]
    return VerificationError("exchange verification failed (code=%s, message=%s)" % (code, message))


def own_uid(venue, credentials, transport=None, host="", max_offset_ms=500, private=()):
    """Read the caller's UID with signed, read-only production requests."""
    uid_host, path, signer, params, account_path, fields, status, success = UID_ENDPOINTS[venue]
    http = transport or Transport(venue, "production", host)
    uid_host = http.host if venue != "binance_um" else uid_host
    public = signer(http, credentials)
    try:
        http.sync(public, max_offset_ms)
    except VenueError as error:
        if error.status != 429 and (error.code == "transport" or error.status in (0, 408) or error.status >= 500):
            raise TransportError(NETWORK_MESSAGE) from None
        raise exchange_error(getattr(error, "response", None), credentials, private) from None
    except Exception:
        raise TransportError("clock verification failed; check the connection, firewall and clock") from None
    body, headers, query = signer(http, credentials).sign("GET", path, params, True)
    try:
        response = http.request("GET", uid_host, path, query, body, headers, include_error_body=True)
    except VenueError as error:
        if error.status != 429 and (error.code == "transport" or error.status in (0, 408) or error.status >= 500):
            raise TransportError(NETWORK_MESSAGE) from None
        raise exchange_error(getattr(error, "response", None), credentials, private) from None
    try:
        if not isinstance(response, dict):
            raise ValueError()
        if status is None:
            if "code" in response:
                raise ValueError()
        elif type(response.get(status)) is not type(success) or response[status] != success:
            raise ValueError()
        account = response
        for part in account_path:
            account = account[part]
        if not isinstance(account, dict):
            raise ValueError()
        for field in fields:
            if field not in account:
                continue
            uid = account.get(field)
            if type(uid) in (int, str) and uid in (0, "0"):
                continue
            if (type(uid) not in (int, str) or venue == "binance_um" and type(uid) is not int or
                    not re.fullmatch(r"[0-9]+", str(uid)) or int(uid) <= 0):
                raise ValueError()
            parent = {"bybit_linear": "parentUid", "okx_swap": "mainUid", "bitget_usdtm": "parentId",
                      "bitget_uta": BitgetUTA_API["uid"]["parent"]}.get(venue)
            return uid, account.get(parent)
        raise ValueError()
    except (ValueError, TypeError, KeyError, IndexError):
        raise exchange_error(response, credentials, private) from None


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON field")
        obj[key] = value
    return obj


def licenses(venue, instant):
    """Validate all signed records before trusting any local cache."""
    try:
        path = Path(os.environ["KIT_LICENSE_FILE"]) if os.environ.get("KIT_LICENSE_FILE") else Path.home() / ".noahedge" / "license.json"
        raw = path.read_bytes()
        records = json.loads(raw, object_pairs_hook=unique_object)
        records = records if isinstance(records, list) else [records]
        if not records:
            raise ValueError()
        matched = []
        for item in records:
            if (not isinstance(item, dict) or set(item) != {"v", "venue", "uids", "holder", "issued_utc", "expires_utc", "sig"} or
                    type(item["v"]) is not int or item["v"] != 1 or item["venue"] not in UID_ENDPOINTS or
                    not isinstance(item["uids"], list) or not item["uids"] or
                    any(not isinstance(u, str) or not re.fullmatch(r"[0-9]+", u) or int(u) <= 0 for u in item["uids"]) or
                    not isinstance(item["holder"], str) or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", item["holder"])):
                raise ValueError()
            dates = []
            for field in ("issued_utc", "expires_utc"):
                value = item[field]
                if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value):
                    raise ValueError()
                dates.append(datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc))
            if dates[0] >= dates[1]:
                raise ValueError()
            message = json.dumps({k: v for k, v in item.items() if k != "sig"}, sort_keys=True,
                                 separators=(",", ":"), ensure_ascii=True).encode("utf-8")
            signature = base64.b64decode(item["sig"], validate=True)
            n, e = int(PUBLIC_KEY["n_hex"], 16), PUBLIC_KEY["e"]
            k = (n.bit_length() + 7) // 8
            if len(signature) != k or int.from_bytes(signature, "big") >= n or k < 62:
                raise ValueError()
            em = pow(int.from_bytes(signature, "big"), e, n).to_bytes(k, "big")
            expected = (b"\x00\x01" + b"\xff" * (k - 3 - 19 - 32) + b"\x00" +
                        bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(message).digest())
            if not hmac.compare_digest(em, expected):
                raise ValueError()
            if item["venue"] == venue and dates[0] <= instant < dates[1]:
                matched.append(item)
        if not matched:
            reason = "expired" if any(item["venue"] == venue and
                       item["expires_utc"] <= instant.strftime("%Y-%m-%dT%H:%M:%SZ") for item in records) else "not covered"
            raise AccessError(reason)
        return matched, hashlib.sha256(raw).hexdigest()
    except AccessError:
        raise
    except Exception:
        raise AccessError("no valid license: missing, invalid, expired or issued in the future") from None


def approve(venue, credentials, checked, expiry, instant):
    end = datetime.strptime(expiry, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    deadline = time.monotonic() + min(86280 - (instant - checked).total_seconds(), (end - instant).total_seconds())
    APPROVED[venue, credential_fingerprint(credentials)] = deadline
    if (end - instant).total_seconds() <= 14 * 86400:
        print("License expires: %s (UTC)" % expiry)
    return True


def verify(venue, credentials, state_dir, transport=None, now=None, *, mode="paper", keys_file=None,
           host="", max_offset_ms=500, retries=0, return_uid=False):
    """Check a personal license for dry run and live; paper and demo pass without one, a key or a request."""
    uid, records = None, []
    try:
        if credentials is not None:
            APPROVED.pop((venue, credential_fingerprint(credentials)), None)
        if mode in ("paper", "demo"):
            PAPER_APPROVED[venue] = time.monotonic() + 86280  # never APPROVED: that one opens production requests
            return "0" if return_uid else True
        instant = now() if callable(now) else now
        instant = time.time() if instant is None else instant
        if not isinstance(instant, datetime):
            instant = datetime.fromtimestamp(instant, timezone.utc)
        if instant.tzinfo is None:
            raise VerificationError("clock verification failed; check the clock")
        instant = instant.astimezone(timezone.utc)
        records, license_hash = licenses(venue, instant)
        if mode not in ("dry", "live"):
            raise VerificationError("unknown access mode")
        if credentials is None:
            raise VerificationError("the production trading key is required; VERIFY cannot authorize dry-run or live orders")
        values = (credentials.identity, credentials.signing, credentials.phrase)
        if (not credentials.identity or not credentials.signing or
                venue in ("okx_swap", "bitget_usdtm", "bitget_uta") and not credentials.phrase or
                any(not isinstance(v, str) or any(ord(c) < 32 or ord(c) > 126 for c in v) for v in values)):
            raise VerificationError("complete credentials for the selected mode are required")
        key_fp = credential_fingerprint(credentials)
        cache_key = venue, key_fp, license_hash
        try:
            cached = MEMORY_PASSES.get(cache_key, {})
            checked = datetime.strptime(cached["checked_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            if (set(cached) == {"venue", "checked_utc", "key_fp", "license_hash", "expires_utc", "uid"} and
                    cached["venue"] == venue and cached["key_fp"] == key_fp and cached["license_hash"] == license_hash and
                    0 <= (instant - checked).total_seconds() < 86280 and
                    licenses(venue, checked)[0] == records):
                expiry = cached["expires_utc"]
                if expiry > instant.strftime("%Y-%m-%dT%H:%M:%SZ"):
                    approve(venue, credentials, checked, expiry, instant)
                    return cached["uid"] if return_uid else True
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass
        private = [v for record in records for v in record["uids"] + [record["holder"]]]
        http = transport or Transport(venue, "production", host)
        for attempt in range(retries + 1):
            try:
                uid, parent = own_uid(venue, credentials, http, host, max_offset_ms, private)
                break
            except TransportError:
                if attempt == retries:
                    raise
                time.sleep(2 ** attempt)
        matched = next((record for record in records if str(uid) in record["uids"] and
                        (str(uid) == record["uids"][0] or venue == "binance_um" or
                         type(parent) in (int, str) and str(parent) == record["uids"][0])), None)
        if matched is None:
            raise AccessError("this account UID is not listed in your license for this venue")
        cached = dict(venue=venue, checked_utc=instant.strftime("%Y-%m-%dT%H:%M:%SZ"),
                      key_fp=key_fp, license_hash=license_hash)
        MEMORY_PASSES[cache_key] = dict(cached, expires_utc=matched["expires_utc"], uid=str(uid))
        approve(venue, credentials, instant, matched["expires_utc"], instant)
        return str(uid) if return_uid else True
    except Exception as error:
        code = 4 if isinstance(error, VerificationError) or not isinstance(error, AccessError) else 3
        reason = str(error) if isinstance(error, AccessError) else "verification could not be completed; check configuration and clock"
        private = [v for record in records for v in record["uids"] + [record["holder"]]]
        if credentials is not None:
            private.extend((credentials.identity, credentials.signing, credentials.phrase))
        reason = redact(reason, private + [uid])
        message = ("Access " + ("could not be verified: " if code == 4 else "refused: ") + reason + ".\n"
                   "Dry run and Live require a personal signed license; Paper and Demo do not. If you have not been approved yet:\n" + ONE_ACCOUNT + "\n"
                   "Use the publisher's link, make one trade of any size (spot is fine; there is no minimum volume), "
                   "then send an access request as docs/ACCESS.md explains.\n")
        link = read_json(resource_path("kit/live/referral_ids.json"))["signup_links"].get(venue)
        if link and link != "PENDING":
            message += "Signup link: " + link + "\n"
        else:
            message += "Signup link: coming soon.\n"
        message += AVAILABILITY + "\n\n" + COMMISSION + "\n" + PRIVACY + "\n" + RESIDENCY + "\n" + POSITION_RISK + "\nSee docs/ACCESS.md"
        print(message)
        raise SystemExit(code) from None
