# Disclaimer

Independent software. Not affiliated with, endorsed or sponsored by Binance, Bybit, OKX or Bitget.

This is educational software, not investment advice. No exchange endorses or sponsors it. There is no
profit promise or live trading record, and we give no performance numbers. Past prices and funding do not predict
future results. Check the code yourself.

You can lose more than you deposit. Leveraged perpetual futures can be liquidated. There are no stop orders or monitoring
between daily runs. Software and exchange APIs can fail. See docs/LIVE.md before using order modes.

Basis risks. The coins you hold stay at the exchange, so you carry its custody risk: it can fail or freeze withdrawals. Binance can change collateral haircuts, the list of assets it accepts as collateral, or its Multi-Assets Mode rules at any time. Auto-exchange can convert your collateral coins when the USDT balance of the wallet is negative. Funding can stay negative for long periods, and then the hedge pays instead of receiving. In extreme market moves auto-deleveraging (ADL) can close a short and leave your coins unhedged. API, network or computer failures can leave the hedge incomplete, and the kit checks only when it runs. Multi-Assets Mode shares margin across the whole USD-M wallet. Exposure grows when prices rise, because the shorts follow the coins, so the account earns or pays funding on more than its equity. Fees and taxes apply and can exceed the funding received. We give no performance numbers; there is no live record.

Dry run and Live require a personal signed license. Paper and Demo do not. For a license, follow docs/ACCESS.md and request it at noahedgebooks@gmail.com after opening an account through the publisher's link and making one trade of any size.

Send the exchange, main-account UID, any sub-account UIDs you trade from, a holder alias, the country you live in and a contact address for receiving the license file to noahedgebooks@gmail.com. For Binance sub-accounts, also send proof that each sub-account belongs to the main account, for example a screenshot of the sub-account list. Never send API credentials or post these details in public issues or discussions.

The holder alias is a short name you choose, matching [A-Za-z0-9-]{1,39}, used only to identify the license in support. The kit never prints it.

The exchange, UIDs, Binance sub-account membership proof, holder alias, country and contact address you send are kept only while your access lasts and deleted within 30 days after it ends, or sooner on request.

Do not share your license file.

The kit has one built-in strategy, Basis (BTC/ETH carry, docs/BASIS.md); you can also run your own targets. Nothing in it promises a profit.

If you already have an account on the exchange you choose, do not open a second one. Exchanges allow one verified account per person. Choose an exchange where you have no account yet.

Binance: the publisher receives 10% of your spot trading fees and 5% of your futures trading fees, and you get 10% and 5% back as a fee discount (Binance referral settings as of November 2026; Binance can change them). Under Binance's rules the futures share and discount last one year from the day you open your futures account.

Bybit: the publisher receives 20% of your net trading fees (Bybit raises it to 25% or 30% at its quarterly tiers) for 365 days after you register, up to Bybit's cap of 5,000 USD per quarter for the publisher. This link gives you no fee discount; Bybit may offer its own new-user bonuses (Bybit referral rules as of November 2026; Bybit can change them).

This applies to every trade in that account, including orders this kit sends, so the publisher earns more when you trade more. broker_tag = off does not stop it.

Binance and Bybit are available now.

OKX: coming soon: the publisher is still confirming OKX's referral rates; no license is issued for OKX yet.

Bitget: coming soon.

The program itself sends nothing to the publisher: no telemetry, no account or trade data; the program talks only to the API hosts of the exchanges. Separately, the exchange's referral program shows the publisher that your account signed up through the link and the fees it pays the publisher from your trades. The publisher uses this to check your request and to receive its commission. The Windows window uses Microsoft Edge WebView2, which follows your Windows diagnostic and SmartScreen settings and may contact Microsoft; the kit itself adds no telemetry.

Passing checks are kept only in process memory (venue, time, key and license hashes, and the account UID) for less than 24 hours; nothing on disk grants access.

You cannot use the referral links or run this kit, Paper and Demo included, if you live in South Korea, the United States or the United Kingdom, anywhere the exchange does not serve, or if you are under the exchange's minimum age (usually 18). Check your local rules.

If the access check fails or your access ends, the kit will not run Dry run or Live. It will not close or change positions it opened. Be ready to close them yourself in the exchange app or website.
Alert on any non-zero exit code: 1 = run refused or stopped (check the STOP file and logs), 3 = not allowed, 4 = could not verify. In every case nothing manages your positions until you fix it. A passing check does not prove legal eligibility.
