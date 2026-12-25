# Noah Edge Crypto Futures Order Kit

A Windows program that places your own futures orders on Binance or Bybit, with limits you set and a STOP file that halts further orders. Practise first with simulated orders (Paper) or the exchange's fake money (Demo): no license, no signup through our link.

- **What it does:** it turns target weights you type (the share of your account for each coin), or the built-in BTC/ETH hedge (Basis), into orders when you press Run.
- **What it does not do:** it does not pick trades for you, promise a profit or watch positions between runs. There is no real-money record, so we show no performance numbers.
- **Who may use it:** not people who live in South Korea, the United States or the United Kingdom, not where the exchange does not serve, not anyone under the exchange's minimum age (usually 18). This holds for practice too.
- **How we earn:** real orders need a personal license for an exchange account opened with our referral code. If you sign up with our referral code, the exchange pays us part of the trading fees you pay.
- **How it was made:** with AI coding tools, checked by automated tests and by practice orders on the exchanges' demo sites. Nobody outside has checked its security. The file is not signed, so Windows shows a warning; check its SHA-256 first.

**You can lose more than you put in.**

![The whole window of the program, showing the Home screen](docs/images/window.png)

## Start on Windows

1. Download the ZIP from the Releases section of the official page: <https://github.com/noahedgebooks/crypto-futures-order-kit>. Check its SHA-256 as [docs/RELEASE_VERIFY.md](docs/RELEASE_VERIFY.md) shows.
2. Extract the whole folder and double-click `NoahEdgeKit.exe`. It opens in its own window and needs no Python.
3. For a first practice, open **Settings** and press **Validate & save settings**. Then open **Run** and press **Run Basis paper**. It reads public prices and shows the hedge for two example amounts. No order is sent.

| Mode | What happens | What it needs |
|---|---|---|
| Paper | Simulated only | Nothing |
| Demo | Orders with fake money on the exchange's demo site | A demo key |
| Dry run | Reads your real account and shows the plan, sends no order | License and trading key |
| Live | Real orders with real money | License and trading key |

The [user guide](docs/USER_GUIDE.md) explains every screen. Read the rest of this page before you sign up for anything.

## Built-in strategy: Basis

The kit has one built-in strategy, Basis (BTC/ETH carry, docs/BASIS.md); you can also run your own targets. Nothing in it promises a profit.

Basis is for Binance USD-M futures only. You hold BTC and/or ETH in your USD-M Futures wallet and the kit sells short the same
quantity of BTCUSDT and ETHUSDT. Price moves then roughly cancel. What is left is the funding rate, a small payment between
traders that can be negative. Read [docs/BASIS.md](docs/BASIS.md) first: it explains the two setup steps you do yourself and every risk.

## Who can use this kit

Anyone may download the kit, read it and share unmodified copies. You cannot use the referral links or run this kit, Paper and Demo included, if you live in South Korea, the United States or the United Kingdom, anywhere the exchange does not serve, or if you are under the exchange's minimum age (usually 18). Check your local rules.

Paper and Demo need no license. Dry run and Live do. How access works: open a NEW Binance or Bybit account through the publisher's link below, make one trade of any size (spot is fine; there is no minimum volume), then send your details. The kit itself costs nothing. Signing up does not automatically grant a license. The link pays the publisher part of your fees whether or not your request is approved, and can keep paying after access ends, subject to the venue limits below.

Independent software. Not affiliated with, endorsed or sponsored by Binance, Bybit, OKX or Bitget.

The order module has placed orders only on the demo sites of Binance (open, close, Basis, Close hedge) and Bybit (open, close), with fake money, first on 2026-11-09, most recently in December 2026. It has not traded real money on any exchange.

Past prices and funding do not show what you will earn. This is educational software, not investment advice. Software, networks and exchanges can fail. There are no stop orders.

If the access check fails or your access ends, the kit will not run Dry run or Live. It will not close or change positions it opened. Be ready to close them yourself in the exchange app or website.

Every run ends with a number, the exit code; 0 means done. Alert on any non-zero exit code: 1 = run refused or stopped (check the STOP file and logs), 3 = not allowed, 4 = could not verify. In every case nothing manages your positions until you fix it.

Write to us only if you want Dry run and Live; practice needs no mail. A UID is your account number at the exchange; it is on your profile page there.

Send the exchange, main-account UID, any sub-account UIDs you trade from, a holder alias, the country you live in and a contact address for receiving the license file to noahedgebooks@gmail.com. For Binance sub-accounts, also send proof that each sub-account belongs to the main account, for example a screenshot of the sub-account list. Never send API credentials or post these details in public issues or discussions.

The holder alias is a short name you choose, matching [A-Za-z0-9-]{1,39}, used only to identify the license in support. The kit never prints it.

The publisher checks the signup and trade, then sends a personal signed license. Ask for an updated license if you add a sub-account. See [docs/ACCESS.md](docs/ACCESS.md).

Licenses last one year. The end date is the expires_utc field in your license file (UTC). Ask for renewal at least two weeks before; renewal needs no further trading.

The exchange, UIDs, Binance sub-account membership proof, holder alias, country and contact address you send are kept only while your access lasts and deleted within 30 days after it ends, or sooner on request.

You may share the unmodified kit. Each person who runs Dry run or Live needs their own license. Do not share your license file. Copies with the access check removed are not allowed (see LICENSE.txt).

Get the kit only from https://github.com/noahedgebooks/crypto-futures-order-kit. The kit handles your exchange API keys, so a copy from anywhere else, especially one with the access check removed, may have been changed to steal keys or place orders you did not ask for. Never enable withdrawals on a key you give to trading software. If you find such a copy, please tell noahedgebooks@gmail.com.

The first UID in the license (uids[0]) is the referred MAIN account. On Bybit, OKX and Bitget, another listed UID is accepted only when the same response's parentUid, mainUid or parentId, respectively, equals uids[0]. On Binance, listed sub-account UIDs are accepted as signed: the publisher signs them only after you show the sub-account belongs to the main account, for example a screenshot of the sub-account list sent privately. An unlisted sub-account is refused on every venue.

If you already have an account on the exchange you choose, do not open a second one. Exchanges allow one verified account per person. Choose an exchange where you have no account yet.

Binance: the publisher receives 10% of your spot trading fees and 5% of your futures trading fees, and you get 10% and 5% back as a fee discount (Binance referral settings as of November 2026; Binance can change them). Under Binance's rules the futures share and discount last one year from the day you open your futures account.

Bybit: the publisher receives 20% of your net trading fees (Bybit raises it to 25% or 30% at its quarterly tiers) for 365 days after you register, up to Bybit's cap of 5,000 USD per quarter for the publisher. This link gives you no fee discount; Bybit may offer its own new-user bonuses (Bybit referral rules as of November 2026; Bybit can change them).

This applies to every trade in that account, including orders this kit sends, so the publisher earns more when you trade more. broker_tag = off does not stop it.

Binance signup link: https://www.binance.com/register?ref=NOAHEDGE

Bybit signup link: https://www.bybit.com/invite?ref=38PAR

Binance and Bybit are available now.

OKX: coming soon: the publisher is still confirming OKX's referral rates; no license is issued for OKX yet.

Bitget: coming soon.

The program itself sends nothing to the publisher: no telemetry, no account or trade data; the program talks only to the API hosts of the exchanges. Separately, the exchange's referral program shows the publisher that your account signed up through the link and the fees it pays the publisher from your trades. The publisher uses this to check your request and to receive its commission. The Windows window uses Microsoft Edge WebView2, which follows your Windows diagnostic and SmartScreen settings and may contact Microsoft; the kit itself adds no telemetry.

Every Dry run and Live run checks the account UID against the signed license. Passing checks are reused only in process memory for less than 24 hours; no disk file grants access. Paper and Demo need no license and no key of your real account.

If you wish, the app can show you your UID. Create an API key with read permission only (on Binance: API Management, tick only Enable Reading, restrict it to your IP). The kit does not check this key's permissions; never give it trading or withdrawal rights.
This key only shows the UID for your access request; no run needs it. Order credentials are separate.

The UID check of Dry run and Live has been tried on Binance with a real read-only key (2026-11-09). On Bybit, OKX and Bitget it has only been tested with mock responses.

## Technical details

### Python source

In the source, the same dashboard runs in your browser. It needs Python 3.9 or newer and no other packages. Double-click
`start_app.bat` (Windows) or `start_app.command` (macOS); [docs/APP.md](docs/APP.md) has the command for Linux, the setup and how keys
are protected. To run the offline tests from the source folder (about a minute, no network):

```
python -B tests/run_all.py
```

### Layout

The source has these folders. The Windows ZIP holds only the built program and the guides.

```
kit/app/           local dashboard, saved keys, schedule helper
kit/live/          order runner: Basis, your own targets, native adapters, paper account, gates and daily scheduler
kit/gate.py        personal signed license and exchange UID access check for Dry run and Live
kit/access/        fixed publisher public key (no shared account list)
examples/          live_example.ini, a settings file for the command line
packaging/         Windows build
tests/             offline tests (run_all.py), a release scan
docs/LIVE.md       orders, settings and recovery (developer design, only in the source: docs/dev/LIVE_DESIGN.md)
docs/              USER_GUIDE, BASIS, ACCESS, APP, RELEASE_VERIFY, the picture above
```

### Live orders (optional)

**Read [docs/LIVE.md](docs/LIVE.md) first.** Perpetual futures can lose more than your deposit.

The order runner supports Binance USD-M, OKX USDT swap, Bybit USDT linear and Bitget USDT-M, with no extra packages. Supply
your own targets, or use the built-in Basis strategy on Binance USD-M. Paper is default; production orders require both `--live` and your matching confirmation
file. Native adapters send no third-party broker attribution. Tests are offline; public contract checks
require an explicit `--network` flag.

If no answer comes from the exchange after an order, the run asks the exchange for that order once more. If its result stays
unknown, the run stops and says so. The order may have gone through all the same.
Look at your positions on the exchange's screen first, then run again.

No broker ID is set in this version, so orders carry no broker tag. `broker_tag = off` disables only order attribution; access checks remain.
