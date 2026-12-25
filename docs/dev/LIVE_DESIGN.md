# Live orders: developer design

Status: implemented 2026-10-30; FIX_FIRST safety repairs applied. See `../LIVE.md` for operation.
Orders have been placed only on the demo sites of Binance and Bybit (see `../LIVE.md`, last section); nothing was tried with real
money. Offline tests use fake accounts.

## Purpose and scope

The order runner translates a user's own signed target weights, or the built-in Basis hedge, into orders on that user's
account.

Supported: Binance USD-M, OKX USDT swaps, Bybit USDT linear, Bitget classic USDT-M and Bitget UTA; crypto USDT perpetuals;
MARKET and immediate-or-cancel LIMIT orders. Native standard-library adapters avoid third-party attribution
and extra dependencies.

No transfers, withdrawals, cancels, stop orders, intraday monitoring or account-setting changes. Use a
separate account: managed positions omitted from targets are closed unless explicitly excluded.

## Technical details

### Module layout

| file | responsibility |
|---|---|
| config.py | validated INI, mode STOP paths, effective confirmation line |
| keys.py | environment or external credential file, redacted credential object |
| common.py | decimal records, response checks, signing primitive, atomic persistence |
| http.py | HTTPS allowlists, timestamps, pacing, quota headers, sanitized transport errors |
| plan.py | pure mapping, sizing, caps, phases and IOC rounding |
| engine.py | gates, account checks, durable sends, recovery, logs and daily summary |
| binance_um.py, okx_swap.py, bybit_linear.py, bitget_usdtm.py, bitget_uta.py | venue signing and wire contracts |
| paper.py | public-only simulated account, costs and historical funding |
| run.py | CLI, trusted strategy calculation, scheduler, explicit pending clearance |
| broker_ids.json, disclosure.txt | publisher attribution configuration and disclosure template |
| ../gate.py, referral_ids.json | signed-license access check and signup links |

### Modes and confirmation

The app and the runner/engine check personal signed licenses for Dry run and Live on all five venues. The fixed key is in kit/access/public_key.json.
Production dry-run/live bind the UID to the actual trading key after keys.load, including --keys-file.
Paper and Demo pass in gate.verify() without a license, a key or a request; that pass is kept apart (PAPER_APPROVED) and never
opens a production request. A dry run with environment = demo is refused in run.authorize() and in Engine, so it cannot use that pass. Confirmations precede all credential reads in live/demo. No publisher service is used.
Binance and Bybit are available now. OKX: coming soon: the publisher is still confirming OKX's referral rates; no license is issued for OKX yet. Bitget: coming soon. No broker ID is set in this version, so orders carry no broker tag.
See ../ACCESS.md for the license format and endpoint contracts.

Paper is default and needs no trading credentials. Dry-run reads the account and logs a plan; Binance validation
sends to the non-matching test endpoint only. Live requires --live plus LIVE_CONFIRM.txt. Demo requires
an INI selecting demo, --live and the same file with a DEMO line. The first line must match exactly:

```
LIVE venue=binance_um max_gross_usdt=1000 max_order_usdt=100 daily_loss_limit_pct=5 broker_tag=on:none refuse_withdraw_permission=on strategy=targets allow_partial_book=off
```

The line binds mode, venue, caps, daily loss, effective broker ID, withdrawal rail, strategy and allow_partial_book
(an enabled Multi-Assets switch appends ` allow_multi_assets_switch=on`). The CLI refuses when `strategy=` in the settings
does not match the command (`--basis` / `--close-hedge` need `basis`, `--targets` needs `targets`). Broker values are
on:<ID>, on:none or off. Any change, including activation of an ID by a kit update, needs re-confirmation.
Disclosure lists the configured IDs from broker_ids.json and the effective attribution each run. An ID is
sent only when enabled, non-placeholder and venue-valid; signup destinations are configured separately.

Demo orders read only KIT_<VENUE>_DEMO_API_* identifiers. Production orders use KIT_<VENUE>_API_* identifiers.
Bitget demo is disabled until refusal of production credentials can be verified. The Binance and Bybit
demo sites have been used; the OKX one has not. Destination hosts are fixed; OKX demo uses the simulated-trading header.

Access verification precedes strategy code. Live/demo confirmations precede every credential read.
Production private modes load their trading credentials before access verification and strategy execution. The strategy still has the user's process permissions and must be trusted.
The shared HTTP transport retains an error body only when the access gate explicitly requests it;
the gate redacts credentials before displaying an exchange code/message. Normal adapter errors and logs
retain their existing sanitized behavior.

### Planning and execution

1. Validate source, UTC cut, finite weights and gross leverage. Non-zero unmapped targets refuse the whole
   plan unless allow_partial_book=on. Auto-mapping considers managed instruments only. Exact native names,
   including those starting with digits, map directly; cross-venue multiplier aliases need explicit mapping.
2. Leave excluded and unmanaged positions alone, but count them. Binance names with Unicode or delivery
   separators are unmanaged; all account positions, dust, open orders and conditional orders still count.
   Never compete with existing open or conditional orders in the same symbol.
3. Keep the largest weights within the symbol cap, at most 49. Optional cap rescaling is off by default.
   Scale total notional to the gross cap, use at most account equity, and clip non-reduce legs to the order cap.
4. Use Decimal sizing toward zero, contract multipliers, venue minimums and maximum-size chunks. Fixed
   decimal notation is used on the wire. IOC tick rounding must stay inside both the slippage and venue bands.
5. Reduce/close first; read the account again at the phase-2 boundary; increase existing positions; then
   open new symbols. Flip openings require flat positions. Filled quantities add to the running symbol count.
6. Check the mode's STOP and cut window before every order. Recheck clock before phase 3. Verify one-way
   account mode and withdrawal permissions; unknown required fields refuse. Never change account settings.

### Unknown outcomes and durable recovery

Write pending state atomically before each possible order request. Transport failures, including broken
2xx bodies or rate headers, HTTP 0/408/429/5xx, clock codes and configured venue unknown-status codes require
client-ID lookup. Conservative unknown-code assumptions are recorded in engine.py; no online verification
was permitted for this repair. An unresolved or failed lookup stops and retains pending state.

After an accepted POST, adapters poll lookups through venue errors for up to two seconds, then return
unknown if unresolved. An order without an answer is never sent again: client IDs may be unique only
among open orders (Binance), so a late first request and a resend could both fill. After an explicit clock or
rate-limit refusal, venues other than Binance permit one same-ID resend when the lookup is absent; a refused resend is
looked up again before its result can be booked. engine.no_answer() is the one rule that tells a refusal from a missing answer. A ban stops immediately. Rate-limit waits are bounded.

Client IDs encode cut, run number, symbol, leg and chunk, using 21 letters/digits. Binance attribution adds
its approved broker prefix. Resume gets a new run number, at most 35 attempts per cut, and first reconciles
durable pending state. An absent order after a restart still requires manual venue review.

Explicit --clear-pending CLIENT_ID --confirm-venue-checked is local, requires an exact ID and exclusive
state lock, and records the cleared order. It leaves STOP and the loss reference intact. Check the venue
for delayed execution, fills, positions and orders before acknowledging; follow ../LIVE.md's procedure.

### State, scheduling and limits

Each venue/mode has an exclusive lock, state file, logs and summaries. Live uses STOP; other modes append
_paper, _dry or _demo to the configured base STOP path. Daily loss breaches do not block another mode.
Log redaction covers literal and JSON-escaped credentials; signed URLs, headers and raw response bodies
are not recorded. Paper fees, spread, funding, reference equity and turnover survive resume.

Relative state and STOP paths start at the INI folder. max_late_min is at most 120; slippage is positive.
Loop mode rejects --resume and --reset-loss-reference. Reset is a conscious one-shot operation; it does not
remove STOP. Scheduling uses server-corrected time, checks STOP while waiting, and reloads config each day.

Bybit and Bitget IOC remain disabled until their venue bands can be verified. Bitget withdrawal permissions
remain unverified and default to refusal under the permission rail. Binance demo keys cannot withdraw, so the demo adapter reports none.

### Verification

The offline suite bans sockets and covers HTTP mock contracts for all five venues, signing, attribution,
credential handling, caps, recovery, CLI gates, scheduler flags and paper accounting.
A trimmed real public Binance exchangeInfo fixture covers non-conforming names. The public contract script
is skipped unless --network is explicit, capped at 20 requests per venue, and includes Binance exchangeInfo.
Real-money execution requires independent verification. Release scanning exempts only
venue-valid configured broker values from token rules; all other privacy rules remain active.

Bitget UTA is a separate v3 adapter; the classic adapter is unchanged. Its `API` table centralizes
unverified paths, parameters, response fields and confidence. Synthetic fixtures are not captured schemas.
Required fields and complete pagination must be present. Withdrawal permission and IOC bands remain
unverified; Bitget demo transport remains disabled. Held-position UTA paper funding refuses until a
settlement-mark contract is verified. Whether its conditional-order read also covers TP/SL and trailing orders is not verified either.

### License and cache verification

License signatures use pure-Python RSASSA-PKCS1-v1_5/SHA-256. Only the test process replaces the public key. Private adapter requests also require a process-local access approval; paper fills and demo requests require paper/demo approval.
The gate syncs public server time before signing the UID read and honors the configured OKX regional host.
The cache binds venue, credential fingerprint and license-file SHA-256; all schemas, signatures and current dates are checked even on hits. Every Dry run and Live run checks the account UID. Both use only a real check retained in process memory for at most 86280 seconds; legacy disk passes are ignored.
Loop rechecks every minute and retries verification failures every 60 seconds until 60 seconds before
the next due time, then exits 4 if still unverified; ineligible licenses/accounts exit 3. Engine construction gates direct use, including pending
clearance. module_hash includes gate.py and access artifacts. The verified UID (Paper and Demo: the fixed text 0) is retained only in process memory for account locking; no pass file, holder alias or credential is saved.
