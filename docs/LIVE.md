# Orders on your account

Independent software. Not affiliated with, endorsed or sponsored by Binance, Bybit, OKX or Bitget.

**Read first. You can lose more than you deposit. Leveraged perpetual futures can be liquidated.**

- If the access check fails or your access ends, the kit will not run Dry run or Live. It will not close or change positions it opened. Be ready to close them yourself in the exchange app or website.
- Paper fills, funding, outages and delistings differ from real trading.
- Nothing watches positions between daily runs. There are no stop orders or take-profit orders. The daily loss
  limit is checked only at the next run; it cannot prevent intraday liquidation.
- Software and exchange APIs fail. Start with paper, then the exchange's demo, then dry-run, then the smallest
  live limits. Orders have been placed only on the demo sites of Binance (open, close, Basis, Close hedge) and Bybit
  (open, close), first on 2026-11-09, most recently in December 2026. Nothing was tried with real money. The OKX and Bitget adapters
  have only offline tests.
- Funds held by an exchange carry that exchange's risks. Local derivatives restrictions, access eligibility
  and taxation are your responsibility. This is educational software, not investment advice.

## Scope and preparation

The app and the order runner/engine require a personal signed license for Dry run and Live, not for Paper and Demo.
Dry run and Live check the exact order key. Paper and Demo use no production key.
See [ACCESS.md](ACCESS.md) to request access to Dry run and Live; never share your license.

You cannot use the referral links or run this kit, Paper and Demo included, if you live in South Korea, the United States or the United Kingdom, anywhere the exchange does not serve, or if you are under the exchange's minimum age (usually 18). Check your local rules.

The kit turns your own signed target weights into MARKET or immediate-or-cancel LIMIT orders on one venue and one
account per run: Binance USD-M, OKX USDT swaps, Bybit USDT linear, Bitget classic USDT-M or Bitget UTA. Only crypto USDT perpetuals
are managed. Restricted managed instruments are targeted to zero with reduce-only closes.

**Use a dedicated sub-account. Every managed position omitted from your targets is closed**, unless excluded
by `exclude_symbols`. Positions outside the supported instrument set are left alone. Existing open orders and
conditional orders count toward the symbol cap; symbols with them are skipped to avoid competing orders.
They are not cancelled. Dust still counts. Use venue-native names in exclusions; exact base aliases also work.

Prepare a one-way account, standard margin (Portfolio Margin unsupported), leverage at least 2 on your chosen
symbols, a trade-only credential without withdrawal permission, and an IP allowlist where available. The kit never
changes leverage, margin mode or position mode. OKX orders explicitly use cross; Bitget orders use crossed.
There are no transfers, withdrawals, cancels, standing limit orders, spot, TradFi, index or proxy support.
Rejected margin orders are logged and skipped. There is no telemetry.

### Bitget Unified Trading Account (bitget_uta)

Select `bitget_uta` for a Bitget Unified Trading Account (UTA). Classic accounts keep `bitget_usdtm`.
UTA accounts reject classic v2 private endpoints with code 40085. This separate adapter uses v3 endpoints.
It is **NOT YET VERIFIED on a real or demo account**: it has never sent an order. The publisher's successful read-only UID check does
not verify this adapter's account, position or order contracts. No Bitget signup link exists yet.

Use `KIT_BITGET_UTA_API_KEY`, `KIT_BITGET_UTA_API_SECRET` and `KIT_BITGET_UTA_API_PASSPHRASE`;
VERIFY and DEMO credentials insert `_VERIFY` or `_DEMO` before `_API`. Each mode requires its own complete set.
The v3 endpoint/field assumptions and confidence levels are in the `API` table of `kit/live/bitget_uta.py` in the source.
Missing required fields or unverifiable pagination refuse the run. Only USDT crypto perpetuals are managed;
the assumed account contract requires cross margin and USDT-only nonzero collateral. No account settings change.

Existing Bitget safeguards remain: withdrawal permission is unknown and refuses private runs by default;
IOC wire formatting exists but planning refuses unverified price bands. Demo hosts and `paptrading: 1`
formatting are registered, but demo transport remains disabled until production-credential refusal is verified.
Paper settlement with held positions also refuses until UTA funding and settlement-mark contracts are verified.

## Technical details

### Credentials

Paper needs no key. Demo uses separate demo credentials for orders. Dry run and Live verify the exact trading key
loaded below. All main and sub-account UIDs must be declared in the personal license.
Every Dry run and Live run checks the account UID and requires credentials and a valid license. Both modes keep passing checks only in process memory after a real UID read; restarting always checks with the exchange.

The app has one more slot, a read-only production key (VERIFY). It only shows your UID for an access request; no run needs it.
Create an API key with read permission only (on Binance: API Management, tick only Enable Reading, restrict it to your IP). The kit does not check this key's permissions; never give it trading or withdrawal rights. See [ACCESS.md](ACCESS.md).

For private trading modes supply environment identifiers, replacing `<VENUE>` with
`BINANCE_UM`, `OKX_SWAP`, `BYBIT_LINEAR`, `BITGET_USDTM` or `BITGET_UTA`:

```
KIT_<VENUE>_API_KEY
KIT_<VENUE>_API_SECRET
KIT_<VENUE>_API_PASSPHRASE
```

Demo uses separate KIT_<VENUE>_DEMO_API_KEY, KIT_<VENUE>_DEMO_API_SECRET and
KIT_<VENUE>_DEMO_API_PASSPHRASE identifiers; production identifiers are never used for demo orders.
Only OKX and Bitget need the third value. Alternatively use `--keys-file <file>` pointing to a user-created
UTF-8 file with the same `NAME=value` lines. Keep it outside both the kit and state folders. On Linux/macOS
only its owner may have file permissions (for example mode 600). Never put credentials in targets, INI,
commands, examples or logs. The runner never writes that file. Printed credential objects are redacted.

Signing happens inside the native adapter. Verified HTTPS sends credentials only to that venue's fixed API
hosts; no redirects or proxies. Binance's permission check uses its own `api.binance.com` host in addition
to `fapi.binance.com`. Full URLs, signed queries, headers and external error bodies are never logged.
The access gate displays only a redacted exchange error code and message on refusal.

### Your targets and first run

The commands in this document are for the Python source. Copy `examples/live_example.ini` (in the source) to your own INI and
choose the venue, state folder and small caps. The kit needs no additional packages.

Create a UTF-8 JSON file with your own weights:

```json
{"cut":"2026-11-02T00:00:00Z","source":"my-strategy-v3","weights":{"BTCUSDT":0.05,"ETHUSDT":-0.05}}
```

Weights are fractions of equity, or of the smaller `capital_usdt`, with signs for long/short. This example is
format only, not a trading recommendation. Use the current UTC cut, not this fixed example date. Exact coin
names map across managed instruments only (BTCUSDT to BTC-USDT-SWAP). Exact same-venue names, including
1000PEPEUSDT, map directly. Cross-venue multiplier names require an explicit `[symbol_map]` entry.
A non-zero unmapped or ambiguous target refuses the entire run before any positions are closed.
Set `allow_partial_book = on` only if you deliberately accept skipping such targets and closing omitted holdings. Duplicate mapped targets and non-finite
weights are refused. Gross weights above `max_gross_leverage` are refused, catching percent/fraction errors.

From the kit folder, inside the daily window:

```
python -I -B kit/live/run.py --config ./my_live.ini --targets ./my_targets.json --once
```

This is paper. It needs no license and sends only
public reads, simulates fills, fees, spread and funding, and saves a simulated
account. Repeated cuts are refused. Use a separate state folder per account; never reuse another account's
state, or a production state folder for demo. Paper is not an exchange demo account.

For a trusted Python function, `--strategy my_strategy:targets` calls `targets(cut)` and writes its returned
weights to `--targets` after the access check (Dry run and Live) and before execution. The function must be importable from the kit root or installed
environment; it runs with your permissions. Its module:function string is recorded as source.

Next steps, in order:

1. Inspect the paper logs and the daily CSV.
2. Use a fresh state folder and `environment = demo`, then `--live` for the exchange's demo mechanism.
   Binance: `demo-fapi.binance.com`; OKX: `www.okx.com` with simulated-trading header; Bybit:
   `api-demo.bybit.com`. Bitget demo is disabled: production credential refusal cannot be verified offline.
   Demo needs separate demo credentials and a `DEMO` confirmation line in `LIVE_CONFIRM.txt`, just as live
   needs a `LIVE` line. The Binance and Bybit demo sites have been used with this kit; the OKX one has not.
3. Add `--dry-run` (license needed, `environment = production`) for private account reads and the plan, without orders. Binance alone supports
   `--dry-run --validate`, which sends the same order parameters to its non-matching order-test endpoint.
   Test requests count toward exchange quotas.
4. Only after your own verification, and with a license, use `environment = production` and `--live`. On the first attempt the
   module prints disclosure and the exact line to write as the first line of `<state_dir>/LIVE_CONFIRM.txt`.
   Write that file yourself, review it, then repeat the command with `--live`. No matching file means refusal.

The confirmation binds mode, venue, gross cap, order cap, daily loss limit, effective broker ID, the
withdrawal-permission rail, the strategy and allow_partial_book. Tag values are `broker_tag=on:<ID>`, `broker_tag=on:none`, or `broker_tag=off`;
the rail is `refuse_withdraw_permission=on|off`. The CLI refuses a command whose strategy (`--basis`/`--close-hedge` = basis, `--targets` = targets) differs from `strategy=` in the settings. Changing any of these requires a new line, including a kit
update activating a broker ID. For example:

```
LIVE venue=binance_um max_gross_usdt=1000 max_order_usdt=100 daily_loss_limit_pct=5 broker_tag=on:none refuse_withdraw_permission=on strategy=basis allow_partial_book=off
```

The line does not show every setting (capital, symbol limits, order type, slippage, cut, host, exclusions). The app
therefore writes a second line, `settings_sha256=<digest of app.ini>`, and scheduled Live or Demo runs started with
the app's schedule command refuse unless it matches the current app.ini. Running the engine by hand with a
hand-written one-line file does not check line 2: you own those settings. Either way, one confirmed run is not a
standing approval for different settings.
Every kit/module/broker-file update also triggers disclosure on the next live attempt. Small caps
limit planned exposure; they do not guarantee maximum losses. The existing state-folder lock remains.
An additional per-user account lock under ~/.noahedge/locks/ uses a salted HMAC of venue, production/demo
environment and verified UID. It refuses concurrent runs for that account across state folders, keys
and modes before account reads or planning. CLI, app, scheduled runs and pending clearance share it.
Paper and Demo have no UID check; each uses one shared local lock name per exchange, so two Paper runs (or two Demo runs) on one
exchange cannot overlap.

### Configuration reference

All keys are under `[live]`, except explicit mappings under `[symbol_map]`. Unknown keys are refused. Boolean
values are `on` or `off`. Relative `state_dir` and `kill_switch_file` paths resolve from the INI file's folder.

| key | default | effect |
|---|---|---|
| venue | binance_um | also okx_swap, bybit_linear, bitget_usdtm |
| environment | production | demo changes only to the venue's demo mechanism; paper stays default |
| host | empty | fixed default host; only hard-coded same-venue hosts accepted |
| state_dir | live_state | account state, logs, run summaries and daily files |
| broker_tag | on | optional publisher attribution; placeholder sends nothing |
| max_gross_usdt | 1000 | uniformly shrinks target notionals |
| max_gross_leverage | 1.0 | refuses sum of absolute weights above this value |
| capital_usdt | empty | equity, or this smaller value |
| max_order_usdt | 100 | clips each non-reduce leg; reductions exempt |
| max_orders_per_run | 150 | includes order resends; stop when reached |
| max_symbols | 49 | cannot exceed 49; includes positions, dust, open and conditional orders |
| cap_rescale | off | optionally rescales kept weights after trimming to symbol cap |
| allow_partial_book | off | explicit opt-in to skip non-zero unmapped targets |
| max_slippage_bp | 50 | must be positive and below 10000; IOC limit distance, MARKET has no price guarantee |
| order_type | market | market or ioc, no resting orders |
| max_clock_offset_ms | 500 | cannot exceed 500; three slow time reads also refuse |
| kill_switch_file | empty | live: `<state_dir>/STOP`; other modes append `_paper`, `_dry`, `_demo` |
| daily_loss_limit_pct | 5 | loss since previous completed run; breach writes STOP |
| max_late_min | 30 | maximum 120; stale cuts and per-order expired windows refuse |
| exclude_symbols | empty | comma-separated names never traded or closed |
| refuse_withdraw_permission | on | enabled or unverifiable withdrawal permission, or an internal/universal transfer permission, refuses private modes (Binance demo keys cannot withdraw, so the demo adapter reports none) |
| cut_utc | 00:00 | UTC daily cut, HH:MM |
| run_delay_s | 30 | wait after cut so funding at the cut belongs to old holdings |
| taker_fee_bp | 4.5 | paper fee on simulated fill notional |
| half_spread_bp | 1.4 | paper adverse fill distance from mark |
| paper_equity_usdt | 1000 | starting balance only for a new simulated account |

Fixed rails: decimal rounding toward zero, venue quantity/notional minimums, market-size splitting, IOC tick
rounding and price bands, close/reduce first, then increases, then new symbols; flip openings require flat
positions after the close. New symbols require a fresh slot. Unique 21-character client IDs identify each
leg/chunk/run. Binance IDs are unique only among open orders; they do not make a resend idempotent.
Binance never resends after an uncertain result, even when lookup finds nothing. At most five API requests/second, with extra slowdown from venue quota headers. Clock is checked
again before new symbols. Kill switch is checked before requests. Nothing changes account settings.

### Broker tag and referral disclosure

How the publisher may earn from your trading.

Binance: the publisher receives 10% of your spot trading fees and 5% of your futures trading fees, and you get 10% and 5% back as a fee discount (Binance referral settings as of November 2026; Binance can change them). Under Binance's rules the futures share and discount last one year from the day you open your futures account.

Bybit: the publisher receives 20% of your net trading fees (Bybit raises it to 25% or 30% at its quarterly tiers) for 365 days after you register, up to Bybit's cap of 5,000 USD per quarter for the publisher. This link gives you no fee discount; Bybit may offer its own new-user bonuses (Bybit referral rules as of November 2026; Bybit can change them).

This applies to every trade in that account, including orders this kit sends, so the publisher earns more when you trade more. broker_tag = off does not stop it.

Binance and Bybit are available now.

OKX: coming soon: the publisher is still confirming OKX's referral rates; no license is issued for OKX yet.

Bitget: coming soon.

The program itself sends nothing to the publisher: no telemetry, no account or trade data; the program talks only to the API hosts of the exchanges. Separately, the exchange's referral program shows the publisher that your account signed up through the link and the fees it pays the publisher from your trades. The publisher uses this to check your request and to receive its commission. The Windows window uses Microsoft Edge WebView2, which follows your Windows diagnostic and SmartScreen settings and may contact Microsoft; the kit itself adds no telemetry.

Every Dry run and Live run checks the account UID against the signed license. Passing checks are reused only in process memory for less than 24 hours; no disk file grants access. The old referral_ok.json file is ignored.

With `broker_tag = on` and an approved broker ID, orders can carry publisher attribution: Binance in the
client ID prefix, OKX in `tag`, Bybit in `Referer`, Bitget in `X-CHANNEL-API-CODE`. No broker ID is set in this version,
so orders carry no broker tag. Broker IDs are separate from the account's referral relationship. Switching `broker_tag = off`
disables only order attribution; it cannot stop the commission described above. Live confirmations bind
the effective broker setting.
See [ACCESS.md](ACCESS.md) for signup, personal licenses and credentials (Dry run and Live only).

### Basis (built-in strategy, Binance USD-M)

`--basis` replaces `--targets`; `--close-hedge` (optionally with `--switch-multi-assets-off`) buys back the hedge.
They cannot be combined with `--targets`, `--strategy`, `--validate` or `--loop`. See [BASIS.md](BASIS.md) for
what a run checks, the report and the risks. A pending order needs `--resume`
exactly as in targets mode; a "hedge mismatch" exit means the positions did not reach the target. Check the exchange before
you run again. The kit never retries.

Basis risks. The coins you hold stay at the exchange, so you carry its custody risk: it can fail or freeze withdrawals. Binance can change collateral haircuts, the list of assets it accepts as collateral, or its Multi-Assets Mode rules at any time. Auto-exchange can convert your collateral coins when the USDT balance of the wallet is negative. Funding can stay negative for long periods, and then the hedge pays instead of receiving. In extreme market moves auto-deleveraging (ADL) can close a short and leave your coins unhedged. API, network or computer failures can leave the hedge incomplete, and the kit checks only when it runs. Multi-Assets Mode shares margin across the whole USD-M wallet. Exposure grows when prices rise, because the shorts follow the coins, so the account earns or pays funding on more than its equity. Fees and taxes apply and can exceed the funding received. We give no performance numbers; there is no live record.

### Daily operation and recovery

`--once` (also the default) attempts the supplied current cut. External scheduler examples, executed from the
kit folder with your chosen interpreter:

```
# cron, UTC host: once daily at 00:01
1 0 * * * cd /path/to/kit && python -I -B kit/live/run.py --config ./my_live.ini --targets ./my_targets.json --once
# systemd timer: OnCalendar=*-*-* 00:01:00 UTC
# Windows Task Scheduler: action python, arguments below, Start in = your kit folder
-I -B kit/live/run.py --config ./my_live.ini --targets ./my_targets.json --once
```

Have your own trusted strategy supply a new current-cut targets file, or add `--strategy`. Add live flags only
after your own review. For a resident process, `--loop` waits by server-corrected time, reloads INI each day,
and exits on its mode-specific STOP. Alert on any non-zero exit code: 1 = run refused or stopped (check the STOP file and logs), 3 = not allowed, 4 = could not verify. In every case nothing manages your positions until you fix it.
Loop access checks retry verification failures every 60 seconds until 60 seconds before the next due time, then exit 4 if still unverified. `--loop` refuses both `--resume` and `--reset-loss-reference`;
these are deliberate one-shot operations. A stale cut is refused; it never catches up missed days by trading old targets.

Logs are JSONL under `logs/<UTC date>_<venue>_<mode>.jsonl`: UTC start timestamp/version/module hash, clock, account, plan,
skips, order result/HTTP status/latency/quota values, reconciliation and end. State and run summaries are
atomic JSON; daily files have nine numeric columns plus a date index. Live gross,
cost, impact, funding and coverage are empty because equity changes cannot identify those components.
Paper funding uses historical settlement rates and settlement marks, long positions paying positive rates.
Missing required settlement prices refuse the run instead of inventing a paper valuation.

Create the active mode's STOP file to stop future requests (live: `STOP`, paper: `STOP_paper`, dry-run:
`STOP_dry`, demo: `STOP_demo`; the suffix also applies to a custom `kill_switch_file`). It does not close positions or cancel existing orders. On daily
loss breach or unknown order state the module creates it itself. Inspect the account at the exchange before
removing it. After a transfer/withdrawal changes equity, use `--reset-loss-reference` consciously to reset
the loss baseline; it does not remove STOP.

"The exchange refused" and "no answer came" are two different things. Refused: the run shows the exchange's code and
logs it (`"answer":"refused"`); the order was not placed. No answer (time limit, broken connection, an answer that cannot
be read, a server error or a venue unknown-status code; logged as `"answer":"none"`): the order may have gone through all
the same. The engine then looks up the client ID and never sends that order again by itself. If the lookup shows no final
result, the run writes the mode-specific STOP, preserves the pending order and says: "No answer came from the exchange
for the order ... It may have gone through all the same. Look at your positions on the exchange's screen first, then run
again." (An order that was answered, but never with a final result, says "The exchange gave no final result" instead.)
The next run refuses until you have done the steps below. The same words are used when no answer comes to the
switch of Multi-Assets Mode; that needs no recovery, only a look and another run, because every run reads the mode and
the positions again before it sends anything.

After an explicit clock or rate-limit refusal (HTTP 429) the engine looks up the client ID as well. Binance never
resends. Other venues permit one same-ID resend after such a refusal and an absent result; a refused resend is looked
up again before any refusal can be booked. A ban stops immediately.
After an accepted POST, lookup errors are polled for up to two seconds, then unresolved state stops the run. Broken runs require `--resume`, use a new run number, and reconcile any durable pending order first;
an absent pending order after a process crash still stops for manual review. Finished cuts cannot be resumed.

In the app window: the Run screen shows a box, "One order has no final result", with the contract, side, quantity and the
order's own number. Look at your positions and your order list on the exchange's screen first. The first button removes the
STOP file (only one that says `order state unknown`) and starts the normal command with `--resume`. If the exchange does not
know the order, the run stops again; when its order list does not show the order either, type the order's number and
press the second button (it runs `--clear-pending`, below, and sends nothing), then the first one again. The box also appears
after a run that stopped in the middle, while your targets still have the same cut. The same settings, targets, keys and typed
Demo/Live line as for a normal start are needed. Lock files are not touched. The steps below are for the command line.

If the pending request never arrived, first stop all kit processes for that account, then check the venue
for the client ID, fills, positions and open/conditional orders. Allow time for delayed requests to settle.
Only after you have established the actual account state, explicitly acknowledge that check:

```
python -I -B kit/live/run.py --config ./my_live.ini --live --clear-pending KCLIENTIDFROMSTATE --confirm-venue-checked
```

Use the exact pending client ID from state (for Binance, check its broker-prefixed wire ID at the venue too).
Use `--dry-run` for dry state; omit mode flags for paper; demo uses its demo INI and `--live`. This local
command requires the matching live/demo confirmation, refuses a wrong ID or active lock, records the cleared
order in state. For Dry run and Live the access check must pass first. Production private modes load and verify the trading
credentials, using a valid cache when available; this can make signed read-only exchange requests. It leaves STOP and the loss reference intact.
Remove the mode-specific STOP yourself only after the check; then use a one-shot `--resume` with current
targets to reconcile. Clearing pending cannot undo an order that arrives later.
After an abrupt process kill, state LOCK files and a hashed account .lock file under ~/.noahedge/locks/
may remain. They are deliberately not removed automatically. Verify no process for that account is running
and reconcile exchange positions and uncertain orders before removing either lock. Locks coordinate only
processes running as this OS user on this computer; they cannot coordinate another user or computer.

### Venue verification limits

- Binance: crypto USDT perpetuals only; delisting/restriction signals block openings. Reduce-only notional
  minimum exemption is applied only here. Permission reads on production use the separate venue host;
  the demo site has no such read. Demo keys cannot withdraw, so the permission check passes there.
- OKX: use the correct regional host (`my.okx.com` is allowlisted for EEA production). Contract size is
  `ctVal * ctMult`; upcoming changes/expiry block openings. Price limits are public endpoint values.
- Bybit: only the default production host is shipped; regional hosts need official verification first.
  Positions must show index 0; an empty account's hedge setting has no independent verified read, and the
  venue must reject index-0 orders if it is in hedge mode. IOC is disabled pending price-band confirmation.
- Bitget: RWA/non-crypto instruments excluded; pending open/exit times block openings. Withdrawal permission
  cannot yet be verified, so private runs refuse by default. Do not disable that gate unless you independently
  verified trade-only permission. IOC is disabled pending price-reference confirmation.

Demo checks, first on 2026-11-09, most recently in December 2026: on Binance (demo-fapi.binance.com) and Bybit (api-demo.bybit.com) the kit
opened two positions with market orders and closed them with reduce-only orders. On Binance it also ran Basis and Close hedge. Nothing has
been tried with real money on any venue. OKX/Bitget private schemas, demo mechanisms and settlement-mark reads remain unverified.
Binance names with Unicode or delivery separators are unmanaged and never traded, but their positions and
orders still count toward the symbol limit. Unsupported or incomplete account fields/pagination refuse the run.
In the source, `docs/dev/LIVE_DESIGN.md` describes the design, and `tests/test_live_network.py --network` is an opt-in public-only
contract check, capped at 20 requests per venue; it does not validate private account state or fills.

The UID check of Dry run and Live has been tried on Binance with a real read-only key (2026-11-09). On Bybit, OKX and Bitget it has only been tested with mock responses.
