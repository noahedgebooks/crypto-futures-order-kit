# Basis: BTC/ETH carry (the kit's built-in strategy)

Basis is the one strategy built into the kit. It exists for Binance USD-M only; on other exchanges the app shows
"Basis: not available yet on this exchange". You can still run your own targets instead (see LIVE.md). Nothing here
promises a profit. You can lose money, including the whole value of your coins. Read the risks and the
last chapter before you use real money.

## How it works, in plain words

You hold Bitcoin (BTC) and/or Ether (ETH). The kit sells short the same quantity of the BTCUSDT and ETHUSDT perpetual
futures on Binance USD-M. When prices move, the coins gain or lose and the shorts do the opposite, so the two roughly
cancel. What remains is funding: perpetual futures exchange a small payment every 8 hours, and when the rate is
positive the shorts receive it. When the rate is negative, the hedge pays. Funding changes all the time.

The coins stay in your USD-M Futures wallet and count as margin for the shorts (Binance Multi-Assets Mode). Nothing
is borrowed and the kit never adds leverage.

## Your two setup steps (the kit never does these)

1. Buy BTC and/or ETH on the Binance spot market. Any amounts; about half each by value is the documented example.
2. Transfer those coins from the Spot wallet to the USD-M Futures wallet in the Binance app or website. You can also
   keep some USDT there as an extra buffer.

One rule: keep that USD-M Futures wallet for Basis only. Multi-Assets Mode makes all of its assets one shared margin
pool, so anything else held there shares the same margin. The kit refuses to run if other positions or open orders
exist.

Also needed: the position mode of the account must be One-way (the kit never changes it; switch it in the Binance
futures settings), and the credentials you save for trading must allow futures and must not allow withdrawals. Your
license and the access check work as for every other Dry run and Live run (see ACCESS.md).

## What the kit does when you press Run

1. **Preflight, every run, before any order.** The kit refuses (exit code 1, a clear message, no orders) unless all of
   this holds: the access check, the permission checks (withdrawals off) and the STOP file checks pass; the position
   mode is one-way; Multi-Assets Mode is on; the account has no open position in any symbol other than BTCUSDT and
   ETHUSDT (and no long in those two) and no open order in any symbol; and the Futures wallet holds BTC and/or ETH of at
   least the exchange minimum order size for that coin. If Multi-Assets Mode is off, a Live or Demo run may switch it
   on once, and only if the setting allow_multi_assets_switch is on (the app asks for this once, with an explanation).
   A dry run never switches it and does not refuse for it: it previews the plan as if the mode were on and says so.
   Otherwise (Live or Demo) the kit refuses and tells you how to switch it yourself.
2. **Target.** The short quantity for each coin is the wallet balance rounded down to the exchange step size. A coin
   whose rounded amount is below the minimum order quantity or minimum notional gets no hedge; the kit logs "too small
   to hedge".
3. **Orders.** The kit brings each position to minus the target. If more short is needed it sends market sell orders for
   the difference; if less, market buy orders marked reduce-only. A difference smaller than one step is skipped. Orders
   go through the same order path as everything else in the kit: client order IDs, write-ahead state, crash recovery,
   the STOP file, max_orders_per_run, max_order_usdt (no single opening order is larger) and max_gross_usdt (the hedge
   may not be larger). No other symbol is ever traded in Basis.
4. **Verify.** After the orders the kit reads the positions again. For each coin, position plus target must be smaller
   than one step. If not, it exits with code 1 and a "hedge mismatch" message. There is no retry loop.
   If the exchange refuses an order or the Multi-Assets switch, the run shows its code. If no answer comes at all and the
   result stays unknown, the run stops and says so: the order or the switch may have gone through all the same. Look at your positions on the exchange's
   screen first, then run again (LIVE.md, Daily operation and recovery).
5. **Report** (log and app): coin balances, shorts, any gap, margin balance, maintenance margin, margin ratio
   (maintenance margin divided by margin balance), exposure (short notional divided by equity), and the funding
   received over the last 7 and 30 days. Warnings: a margin ratio of 30% or more (WARN); exposure of 2.5 times equity
   or more (WARN, with the manual re-strike advice: close part of the shorts, then move part of the coins back to Spot
   and sell them); funding negative over the last 7 days (INFO). The kit never adds leverage and never trades anything
   to "fix" a warning.

## Close hedge

The **Close hedge** button in the app (and `--close-hedge` on the command line) buys back every BTCUSDT and ETHUSDT
short with reduce-only market orders and leaves your coins where they are, unhedged. It uses the same confirmation as
Live or Demo. Optionally it then switches Multi-Assets Mode off, only if no position or order is left in the account.

## Modes

- **Paper:** you type virtual BTC and ETH amounts (settings paper_btc and paper_eth). A new app starts with 0.01 and 0.1 as an
  example, not a recommendation; on the command line both are 0 until you set them. The kit shows the hedge it would
  place and today's estimated funding per day (notional x current funding rate x 3 settlements per day, from public
  data). It is not a simulation of results. Paper needs no key and no license; it
  reads no balances and places nothing.
- **Dry run** (needs a license): preflight and the order plan against your real account. No orders, no mode switch (if Multi-Assets Mode is
  off it still shows the plan and adds a line saying so). It also prints suggested limits that would let this hedge
  run: max_gross_usdt about 1.5 times the hedge (the rail itself only needs the hedge value; the extra half leaves room
  for price rises), a max_order_usdt of about a fifth of the biggest leg (at least 200 USDT, so the hedge goes out in
  pieces, not one large market order), and max_orders_per_run for those pieces plus one resend per coin.
  The default limits are small, so most real hedges are refused until you raise them. The same line appears in
  a refusal; the kit never raises a limit by itself. A refusal for the limits or for missing coins comes before any
  Multi-Assets Mode switch, so a refused run leaves the mode as it was. In the app, **Use these limits** fills the three Settings fields
  and you press Save.
- **Demo:** the same as Live on the Binance demo exchange (fake money). It needs a demo key and no license.
- **Live** (needs a license): real orders, with the live acknowledgement the kit always asks for, plus the Basis risks below.

## Running it

In the app, Settings -> Strategy is "Basis (BTC/ETH carry)" by default on Binance. Basis needs no targets. On the
command line of the Python source:

```
python -I -B kit/live/run.py --config ./my.ini --basis --once                  # Paper
python -I -B kit/live/run.py --config ./my.ini --basis --dry-run --once
python -I -B kit/live/run.py --config ./my.ini --basis --live --once
python -I -B kit/live/run.py --config ./my.ini --close-hedge --live --once --switch-multi-assets-off
```

Basis is not time-sensitive. It runs when you press Run and, if you set up a daily schedule with your own scheduler, once a
day after 00:05 UTC (use the commands the app's History screen shows; the app never creates a task). `--loop` is not
used for Basis. Settings that matter: max_gross_usdt (must cover the hedge), max_order_usdt (hedge orders are split
into pieces of at most this size), max_orders_per_run, daily_loss_limit_pct, refuse_withdraw_permission (keep on) and
allow_multi_assets_switch. max_gross_leverage does not apply to Basis because the exposure warning above covers it.
max_gross_usdt limits only opening (sell) orders; reduce-only buy orders always go through.

Before the first run set max_gross_usdt above the hedge value with room for price rises, and max_order_usdt to at
least 200 (Binance requires at least 100 USDT per BTCUSDT order). The defaults (1000 and 100) refuse almost every
real hedge. Moving coins out of the Futures wallet, including the manual re-strike described above, lowers the margin
balance. Reduce-only runs never trigger the daily loss limit, but a run that opens new shorts right after a transfer
can: it then writes STOP. Delete STOP and run once with --reset-loss-reference on the command line after any transfer.
Alert on any non-zero exit code, as for every run: nothing manages your positions between runs.

## What the kit does not do

- It does not buy or sell coins on the spot market and never moves money between wallets.
- It does not change the position mode, add leverage, place stop orders or watch the account between runs.
- It does not trade any symbol other than BTCUSDT and ETHUSDT, and does not re-strike or rebalance when a warning shows.
- It does not hedge an amount below the exchange minimum order.
- Other exchanges: "Basis: not available yet".

## Risks

- Custody: your coins are held by the exchange. The exchange can fail or freeze withdrawals.
- Binance can change collateral haircuts, the list of assets it accepts as collateral, or the Multi-Assets Mode rules.
- Auto-exchange can convert your collateral coins when the USDT balance of the wallet is negative.
- Funding can stay negative for long periods, and then the hedge pays instead of receiving.
- In extreme market moves auto-deleveraging (ADL) can close a short and leave your coins unhedged.
- API, network or computer failures can leave the hedge incomplete. The kit checks only when it runs.
- Multi-Assets Mode shares margin across the whole USD-M wallet.
- Exposure grows when prices rise, because the shorts follow the coins. The account then earns or pays funding on more
  than its equity.
- Fees and taxes apply and can exceed the funding received.
- We give no performance numbers; there is no live record.

## No performance numbers

We give no performance numbers. There is no real-money record. What you receive is funding minus fees, and it can be
negative. Before you start, look at the current funding of BTCUSDT and ETHUSDT on the exchange's own screen.
