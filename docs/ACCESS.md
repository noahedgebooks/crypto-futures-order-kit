# Access to this kit

Paper and Demo (fake-money practice) need no license, no signup through our link and no real-account key. For Dry run and Live you need your personal signed license file and credentials for the exchange account you use. Anyone may download this public kit, read it and share unmodified copies. Running it, Paper and Demo included, is not for everybody: the country and age rule is at the end of "Links and commission" below. Binance and Bybit are available now. The kit costs nothing.

The kit has one built-in strategy, Basis (BTC/ETH carry, docs/BASIS.md); you can also run your own targets. Nothing in it promises a profit.

The program checks your license and account UID on every Dry run and Live run. Both modes read your account ID from the exchange at startup and may reuse that real check only in the same process for less than 24 hours. Restarting always checks again. No disk cache authorizes access.

Every Dry run and Live run checks the account UID against the signed license. Passing checks are reused only in process memory for less than 24 hours; no disk file grants access. The old referral_ok.json file is ignored. The program talks only to the API hosts of the exchanges. It sends nothing to the publisher.

Independent software. Not affiliated with, endorsed or sponsored by Binance, Bybit, OKX or Bitget.

## Request access to Dry run and Live

Paper and Demo need no license. Dry run and Live do. How access works: open a NEW Binance or Bybit account through the publisher's link below, make one trade of any size (spot is fine; there is no minimum volume), then send your details. The kit itself costs nothing. Signing up does not automatically grant a license. The link pays the publisher part of your fees whether or not your request is approved, and can keep paying after access ends, subject to the venue limits below.

If you already have an account on the exchange you choose, do not open a second one. Exchanges allow one verified account per person. Choose an exchange where you have no account yet.

1. Use the link below and make one trade of any size. Spot is fine; there is no minimum volume.
2. Find your UID on your profile page in the exchange app. Send the exchange, main-account UID, any sub-account UIDs you trade from, a holder alias, the country you live in and a contact address for receiving the license file to noahedgebooks@gmail.com. For Binance sub-accounts, also send proof that each sub-account belongs to the main account, for example a screenshot of the sub-account list. Never send API credentials or post these details in public issues or discussions.
3. The publisher checks the signup and trade, then sends a personal signed license. Ask for an updated license if you add a sub-account.

The holder alias is a short name you choose, matching [A-Za-z0-9-]{1,39}, used only to identify the license in support. The kit never prints it.

Licenses last one year. The end date is the expires_utc field in your license file (UTC). Ask for renewal at least two weeks before; renewal needs no further trading.

The exchange, UIDs, Binance sub-account membership proof, holder alias, country and contact address you send are kept only while your access lasts and deleted within 30 days after it ends, or sooner on request.

You may share the unmodified kit. Each person who runs Dry run or Live needs their own license. Do not share your license file. Copies with the access check removed are not allowed (see LICENSE.txt).

Get the kit only from https://github.com/noahedgebooks/crypto-futures-order-kit. The kit handles your exchange API keys, so a copy from anywhere else, especially one with the access check removed, may have been changed to steal keys or place orders you did not ask for. Never enable withdrawals on a key you give to trading software. If you find such a copy, please tell noahedgebooks@gmail.com.

The first UID in the license (uids[0]) is the referred MAIN account. On Bybit, OKX and Bitget, another listed UID is accepted only when the same response's parentUid, mainUid or parentId, respectively, equals uids[0]. On Binance, listed sub-account UIDs are accepted as signed: the publisher signs them only after you show the sub-account belongs to the main account, for example a screenshot of the sub-account list sent privately. An unlisted sub-account is refused on every venue.

## Links and commission

If you sign up with our referral code, the exchange pays us part of the trading fees you pay.

Binance signup link: https://www.binance.com/register?ref=NOAHEDGE

Bybit signup link: https://www.bybit.com/invite?ref=38PAR

Binance: the publisher receives 10% of your spot trading fees and 5% of your futures trading fees, and you get 10% and 5% back as a fee discount (Binance referral settings as of November 2026; Binance can change them). Under Binance's rules the futures share and discount last one year from the day you open your futures account.

Bybit: the publisher receives 20% of your net trading fees (Bybit raises it to 25% or 30% at its quarterly tiers) for 365 days after you register, up to Bybit's cap of 5,000 USD per quarter for the publisher. This link gives you no fee discount; Bybit may offer its own new-user bonuses (Bybit referral rules as of November 2026; Bybit can change them).

This applies to every trade in that account, including orders this kit sends, so the publisher earns more when you trade more. broker_tag = off does not stop it.

Binance and Bybit are available now.

OKX: coming soon: the publisher is still confirming OKX's referral rates; no license is issued for OKX yet.

Bitget: coming soon.

You cannot use the referral links or run this kit, Paper and Demo included, if you live in South Korea, the United States or the United Kingdom, anywhere the exchange does not serve, or if you are under the exchange's minimum age (usually 18). Check your local rules.

## What the publisher sees

The program itself sends nothing to the publisher: no telemetry, no account or trade data; the program talks only to the API hosts of the exchanges. Separately, the exchange's referral program shows the publisher that your account signed up through the link and the fees it pays the publisher from your trades. The publisher uses this to check your request and to receive its commission. The Windows window uses Microsoft Edge WebView2, which follows your Windows diagnostic and SmartScreen settings and may contact Microsoft; the kit itself adds no telemetry.

Your manual request and the exchange's referral reports are separate from the program.

## If access is refused

If the access check fails or your access ends, the kit will not run Dry run or Live. It will not close or change positions it opened. Be ready to close them yourself in the exchange app or website.

Alert on any non-zero exit code: 1 = run refused or stopped (check the STOP file and logs), 3 = not allowed, 4 = could not verify. In every case nothing manages your positions until you fix it.

For a failed verification, check the connection, firewall, clock, permissions and selected account. Never send credentials or signed requests for support. Share only the redacted reason and exchange code.

See [../DISCLAIMER.md](../DISCLAIMER.md) and [LIVE.md](LIVE.md).

## Technical details

### Bitget Unified Trading Account (bitget_uta)

UTA accounts select `bitget_uta`; classic accounts keep `bitget_usdtm`. UTA reads its UID from
`GET /api/v3/account/info` (`data.userId`, optional `data.parentId`). A main account need not report a parent;
a listed sub-account still must report the signed main UID. This adapter is **NOT YET VERIFIED on a real
or demo account**: it has never sent an order. The publisher's read-only UID check does not verify its trading contracts.
There is no Bitget signup link yet (`PENDING`). Use separate `KIT_BITGET_UTA_API_*`,
`KIT_BITGET_UTA_VERIFY_API_*` and `KIT_BITGET_UTA_DEMO_API_*` credential sets, each including a passphrase.
Existing license, permission and demo safety checks remain; see [LIVE.md](LIVE.md) for UTA limitations.

### License and credentials

Save the personal license at `~/.noahedge/license.json`, or set `KIT_LICENSE_FILE` to its location. Every Dry run and Live run requires credentials and a valid license, including cache hits.

- Paper and Demo need no license and no production credentials.
- Production dry-run/live verify the exact credentials used by the adapter, including `--keys-file` entries.
- Demo orders use separate demo credentials; no production host is contacted for access.

Create an API key with read permission only (on Binance: API Management, tick only Enable Reading, restrict it to your IP). The kit does not check this key's permissions; never give it trading or withdrawal rights.
This is the VERIFY key: it only shows the UID for your access request; no run needs it. Trading credentials are separate and described in [LIVE.md](LIVE.md).

`<VENUE>` is `BINANCE_UM`, `BYBIT_LINEAR`, `OKX_SWAP`, `BITGET_USDTM` or `BITGET_UTA`. VERIFY uses `KIT_<VENUE>_VERIFY_API_KEY`, `KIT_<VENUE>_VERIFY_API_SECRET` and, for OKX/Bitget, `KIT_<VENUE>_VERIFY_API_PASSPHRASE`. Production private modes use `KIT_<VENUE>_API_*`; demo orders use `KIT_<VENUE>_DEMO_API_*`. Partial sets refuse; different sets are never mixed.

`--keys-file` accepts the same `NAME=value` entries. Keep it outside the kit and state folders; on Linux/macOS only the owner may read it. Never paste credentials into commands or targets.

Orders use the INI settings. A production regional host is used for UID reads only if allowlisted for that venue; OKX supports `my.okx.com`.

The UID check of Dry run and Live has been tried on Binance with a real read-only key (2026-11-09). On Bybit, OKX and Bitget it has only been tested with mock responses.

### Signed records

`kit/access/public_key.json` is fixed; no runtime setting replaces it. License JSON contains one object or a list. Each record has exactly `v` (integer 1), `venue`, `uids` (positive digit strings, main first), `holder`, `issued_utc`, `expires_utc` and `sig`. Dates use exact `YYYY-MM-DDTHH:MM:SSZ` UTC timestamps. Every record's schema and signature is checked. Other venues and out-of-range dates are skipped; no current matching record means refusal with reason `expired` or `not covered`.

The signed message is `json.dumps(fields_except_sig, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")`. Base64 RSASSA-PKCS1-v1_5/SHA-256 is checked in pure Python. Duplicate/unknown fields, malformed dates, invalid base64 and invalid signatures refuse. Only tests replace the public key. UIDs and holder aliases are never printed. The holder alias is a short name you choose, matching [A-Za-z0-9-]{1,39}, used only to identify the license in support. The kit never prints it. A matched license within 14 days of expiry prints its UTC expiry date.

### Exchange reads and adapter approval

The gate syncs public server time before signing the read-only UID request. The configured clock offset cap of at most 500 ms applies. Slow round trips refuse. HTTP 429 is not retried by the gate.

| Venue | UID request | UID / parent field |
|---|---|---|
| binance_um | api.binance.com/api/v3/account?omitZeroBalances=true | uid / signed sub-account list |
| bybit_linear | api.bybit.com/v5/user/query-api | result.userID / result.parentUid |
| okx_swap | www.okx.com/api/v5/account/config (or my.okx.com) | data[0].uid / data[0].mainUid |
| bitget_usdtm | api.bitget.com/api/v2/spot/account/info | data.userId / data.parentId |
| bitget_uta | api.bitget.com/api/v3/account/info | data.userId / optional data.parentId |

Production private adapter requests require process-local approval for the venue and credential fingerprint. Paper and demo approval is given without a license and never opens a production request. Approval expires with its check window or license, whichever comes first. Engine production status comes from the adapter. Source checks are not copy protection; removing the access check is prohibited by LICENSE.txt.

### Cache and loop

Dry run and Live read the signed UID at startup and keep a passing check only in process memory, bound to venue, credential fingerprint and license-file hash, for at most 86280 seconds. No mode reads or writes a disk access pass; legacy referral_ok.json files are ignored and may be deleted. Every Dry run and Live run checks the account UID using a real exchange read or a still-valid pass from that same process. Every hit revalidates all signatures and current license dates; changed credentials, license bytes, venue or eligible records require a new UID read. Hits never extend the original check time. The verified UID stays in memory for the account lock and is never written to a pass file.

`--loop` rechecks each minute while waiting and before execution. Verification failures retry every 60 seconds until 60 seconds before the next due time, then exit 4 if still unverified. Access refusal exits 3 immediately; STOP remains responsive during waits. Expired licenses cannot use cached passes. Publisher revocation is not learned until license replacement or expiry; key-status changes may take nearly 24 hours to be noticed. Keep personal files and state private.
