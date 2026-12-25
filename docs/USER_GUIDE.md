# Noah Edge Crypto Futures Order Kit: Windows user guide

This program helps you save keys, set limits, enter your own targets and review runs. **Paper and Demo (practice with
fake money) need no license, no signup through our link and no key of your real account.** Dry run and Live, which use your real
account, need a personal license (chapter 3). People who live in South Korea, the United States or the United Kingdom, or where the
exchange does not serve, or who are under the exchange's minimum age (usually 18), may not run it. This holds for Paper and Demo too.
The program has one built-in strategy, Basis (BTC/ETH carry), and also runs your own targets. It promises no profit. You can lose more than
you deposit. There are no stop orders or monitoring between daily runs. If access expires or a
run fails, the program does not close your positions. You must manage them at the exchange.

## Download, check and open

1. Download the Windows release only from the publisher's official GitHub page:
   <https://github.com/noahedgebooks/crypto-futures-order-kit>. Open its Releases section and choose
   `NoahEdgeKit-1.1.4-windows.zip` (or the newer version published there). Do not use a copy from a
   message, mirror, sponsored search result or someone offering to remove the license check.
2. Before opening the program, compare its SHA-256 with the value on that official release page.
   In Windows File Explorer, open Downloads, type `cmd` in the address bar, and press Enter. Run:

   ```bat
   certutil -hashfile NoahEdgeKit-1.1.4-windows.zip SHA256
   ```

   Replace the filename if the version differs. Compare all 64 hexadecimal characters, ignoring
   spaces and letter case. If they differ, do not run it; delete the download and contact the
   publisher. A hash checks that the files match the release; it does not prove the program is safe.
3. Right-click the ZIP and choose **Extract All**. Keep the entire extracted `NoahEdgeKit` folder,
   including `_internal`. Do not move just the EXE or run it from inside the ZIP. In that extracted
   folder you can also check the EXE against the separately published EXE hash:

   ```bat
   certutil -hashfile NoahEdgeKit.exe SHA256
   ```

4. Double-click **NoahEdgeKit.exe**. Python is not required. The dashboard opens in its own window,
   without a browser or address bar. The Windows build uses Microsoft Edge WebView2 Runtime. If
   the renderer cannot start, obtain that runtime from Microsoft through your normal trusted
   installation process; do not download random DLL files. This program does not install it.
5. The program is **not code-signed yet**, so the first time you open it Windows may show a blue box,
   **Windows protected your PC**, for an "Unknown publisher". Windows shows this for programs without a
   code-signing certificate; the hash check in step 2 is how you confirm your copy. Only if step 2 matched:
   1. Click **More info** (the small link under the message).
   2. Check that the app is `NoahEdgeKit.exe` and the publisher is "Unknown publisher".
   3. Click **Run anyway**.
   Do not turn SmartScreen off. If there is no **Run anyway** button (some work or school computers
   block it), ask your administrator.

The footer shows the program version. There is no automatic updater or telemetry. Keep your
computer protected: other software running as your Windows user can still access your account data.

## 1. Home

Read the warnings and check the exchange, saved-key count, license status and last run. To practise with Paper you
need no key and no license: choose the exchange, save **Settings**, then open **Run**.
The program runs the built-in Basis strategy (Binance only) or the targets you supply.

## 2. Exchange and keys

Choose **Binance USD-M** or **Bybit USDT linear**. OKX and Bitget cannot be selected yet. Never send
API keys or secrets to the publisher or put them in a support request. Never enable withdrawals.
Also leave internal and universal transfer permissions off (the kit refuses a trading key that has
them). Use an IP restriction and preferably a dedicated account or sub-account for trading;
**Test connection** warns when a Binance key is not limited to your IP address.

Save only the slot your mode needs. Paper needs none:

| Slot | What to enter | Used for |
|---|---|---|
| Read-only production key | A separate real-exchange key with reading only; no trading or withdrawals | Shows your UID for your access request; no run needs it |
| Production trading key | A real-exchange key with the necessary reading/trading rights; no withdrawals | Dry run and Live (license needed) |
| Demo key | Fake-money exchange credentials; never a production trading key | Demo |

Fields clear after saving. Only the last four characters of the key ID are shown. **Test connection**
reads the exchange and shows a UID (not for the demo key); it does not place orders or grant access. A pre-license test can
show that a license is needed; after a license is imported it also says whether the license covers
that account. A failed test writes its reason under the button. Use **Copy UID** for the request below. Keep the read-only key
read-only yourself; the program does not establish that its permissions are read-only.

## 3. Request and import a license (only for Dry run and Live)

Skip this chapter if you only want to practise with Paper and Demo. The country and age rule at the start of this guide still holds.

Read the access, referral commission, age, residence and one-account disclosures on this screen
and in [ACCESS.md](ACCESS.md). If you already have an exchange account, do not open a second one.
Signup and trading do not guarantee approval. Referral fees can continue after access ends.

Follow the publisher's signup link only if you qualify and choose to proceed, then make one trade
of any size (spot is fine; there is no minimum volume). Fill in your main UID, traded sub-account
UIDs, a holder alias, the country you live in and a contact address. The alias is 1 to 39 letters, digits or hyphens.
Choose **Copy request text**, review it, and send it yourself to **noahedgebooks@gmail.com**.
For Binance sub-accounts, also provide proof of membership in the main account. Do not post these
details publicly. The program never sends the email.

Import the personal signed JSON file sent by the publisher using **Choose license file...**.
The selected filename appears beside the button; it is also usable with the keyboard. Do not
edit it or share it. Invalid signatures or expired/unsupported licenses are refused. A valid
license still requires the correct account on each Dry run and Live run. Ask for renewal at least two weeks before
the displayed UTC expiry, and an updated license if you add a sub-account. Request details (your country included) are kept
while access lasts and deleted within 30 days after it ends, or sooner on request.

## 4. Settings

Choose **production** for Paper, Dry run and Live; choose **demo** for Demo. Keep a separate state
folder per account and environment. The default is `~/.noahedge/state/<venue>`; on Windows `~` means
your user folder. When you switch the environment to demo while the default folder is shown, the app
changes it to `<venue>-demo` so the two never share files; check the folder before you save. The app
remembers the last folder you saved for each exchange (in `~/.noahedge/app.json`) and loads it again
when you reopen the app or select that exchange; the sidebar shows the environment and folder in use.
Right after the app opens, and during an exchange check, the page can need a few seconds. A click
during that time shows "Still working on the previous step"; wait a moment and click again.

Start with small exposure and order limits. These caps do not guarantee a maximum loss. Review the
symbol cap, daily loss limit, UTC cut and run window. Leave withdrawal refusal enabled; the app
will not save production settings with it off. Advanced settings are explained beside each field. **Validate & save settings** checks the values and shows
the exact settings file written. Never put credentials in settings or targets.

## Basis: the built-in strategy

On Binance the app starts with the strategy **Basis (BTC/ETH carry)** (Settings -> Strategy). Read
[BASIS.md](BASIS.md) before you use it: it explains the plan in plain words, your two setup steps (buy BTC/ETH on the
Binance spot market, then transfer the coins from the Spot wallet to the USD-M Futures wallet in the Binance app or
website), what the kit does and does not do, and why we give no performance numbers. Keep that Futures wallet for Basis only.
Basis needs no targets. On the Run screen, **Paper** shows the hedge for the virtual BTC and ETH amounts in
Settings and today's funding estimate. A new app starts with 0.01 BTC and 0.1 ETH: an example, not a recommendation. **Dry run** checks your real account and plans the orders without sending any (it works even before Multi-Assets Mode is on, and it shows suggested limits for this hedge; the app's **Use these limits** button fills the three Settings fields, and you press Save). A run that is refused for its limits or coins never changes your account's Multi-Assets Mode; if a later step refuses a run that already switched the mode on, the output says so.
**Live** (and Demo) place market sell orders for the short side, check the result and print a report. The Run screen
asks once whether a Live or Demo run may switch Multi-Assets Mode on for you; the answer is part of the confirmation
line. **Close hedge** buys back every BTCUSDT and ETHUSDT short and leaves your coins where they are (in Dry run
it is a preview and sends nothing). If you tick "Then switch Multi-Assets Mode off", the typed line must also end
with ` switch_off=on`; the page tells you. For a daily
run, use the schedule commands under History, once a day after 00:05 UTC.

Basis risks. The coins you hold stay at the exchange, so you carry its custody risk: it can fail or freeze withdrawals. Binance can change collateral haircuts, the list of assets it accepts as collateral, or its Multi-Assets Mode rules at any time. Auto-exchange can convert your collateral coins when the USDT balance of the wallet is negative. Funding can stay negative for long periods, and then the hedge pays instead of receiving. In extreme market moves auto-deleveraging (ADL) can close a short and leave your coins unhedged. API, network or computer failures can leave the hedge incomplete, and the kit checks only when it runs. Multi-Assets Mode shares margin across the whole USD-M wallet. Exposure grows when prices rise, because the shorts follow the coins, so the account earns or pays funding on more than its equity. Fees and taxes apply and can exceed the funding received. We give no performance numbers; there is no live record.

## 5. Targets (My own targets)

Enter your own symbol weights or use **Choose targets file...** to load a targets JSON file.
The selected filename appears beside the button. Weights are fractions of equity:
`0.05` means 5%; `-0.05` means a 5% short. These numbers explain the format and are not recommendations.
An empty target list closes managed positions. Omitted managed holdings are closed unless excluded.

Check the source name and UTC cut carefully, then choose **Validate & save targets** and **Check
exchange symbols**. A symbol check is a preview; the run checks current account and exchange data
again. Use fresh targets for the intended cut. Do not relabel stale targets.

## 6. Paper first, then Demo, Dry run and Live

1. **Paper first:** use production settings. No license and no key are needed.
   Select **Paper** and choose **Run paper**. Fills, costs and balances are simulated. Exchange
   reads still need a connection. Review output and History before trying another mode.
   A run with your own targets starts only in the run window, up to 30 minutes after the UTC cut (00:00 at first). To practise at
   any other time, set **Daily cut (UTC)** in Settings to a minute that has just passed and save; then press **Use current UTC cut** on the
   Targets screen and save again. Basis has no such window.
2. **Demo:** save settings with the demo environment and a separate demo state folder. Save a demo
   key, which you make yourself on the exchange's demo site (it may ask for your own exchange login). No license is needed. Choose Demo, type the exact displayed DEMO
   confirmation and tick the fake-money acknowledgement. It sends orders to the exchange demo.
   Existing permission and adapter checks can refuse it; do not turn off safety settings just
   to make a check pass. Binance demo keys cannot withdraw real funds, so the kit treats the
   withdrawal check as satisfied on the Binance demo exchange and leaves the rail on; Bybit IOC is
   also disabled.
3. **Dry run** (license needed): return to production settings and the intended production state folder. It uses
   the actual trading key and real-account checks, but sends no orders. It needs a real production
   trading key; there is no Dry run on the Demo exchange. When a key slot is missing, the Run button
   stays disabled and the reason is shown under it. Read every refusal and
   inspect the exchange account. A successful dry run does not guarantee a later live fill.
4. **Live** (license needed): review the actual account, targets, UTC cut, environment and all limits again.
   On Run, review the saved settings and targets and both SHA-256 digests. The displayed confirmation
   line includes the settings digest, so even advanced-setting changes require a new confirmation.
   Any file change after review refuses the run; reopen Run and review again. Each accepted run uses
   its own read-only snapshot of those files. Choose Live, type the entire exact confirmation line
   and tick **I understand this sends real
   orders**. Only **Run live (real money)** starts the run. Confirmation does not bypass license,
   clock, STOP, permission, account, symbol or execution checks.

During a run the **Stop future requests** button writes the kit's STOP file: no further order
request is sent. It does not close positions or cancel orders already accepted; remove the STOP file in the state
folder (after checking the exchange) before the next run.

During a run the mode controls are locked to the actual server-reported mode. A red
**LIVE - real orders in progress** banner remains visible when you change screens. Demo and Dry run
use amber banners. Every new Dry run or Live process checks the account UID with the exchange; no saved
disk pass grants access.

Closing the native window during a run asks whether to close after the run finishes. **No** keeps
the window open. **Yes** lets the child finish, including any orders it may still send, and then
closes. It does not cancel orders or flatten positions. **Quit app** is disabled during runs.
Do not use Task Manager as a normal stop button. For an order without a final result see chapter 7; for a deliberate STOP
follow [LIVE.md](LIVE.md); inspect the exchange before deleting STOP, locks or pending state.

## 7. Results and History

| Result | Meaning and next step |
|---|---|
| 0 - Done | The run completed. Review the output, event logs and exchange account. It is not a profit result. |
| 1 - Refused or stopped | Check output, STOP and logs. Inspect positions and uncertain orders before recovery. |
| 3 - Not allowed | Check license coverage, expiry and the actual account. Contact the publisher if necessary. |
| 4 - Could not verify | Dry run and Live: check license, keys, connection and computer clock. Verification did not complete. |
| 2, or another unexpected result | A command/launch error or unexpected interruption. Inspect logs and the exchange; ask for support without sending keys. |

For **every non-zero result**, nothing manages open positions until the issue is fixed. Check and
manage them yourself at the exchange. A refusal or a deleted local file does not undo an accepted order.

**Refused** and **no answer** are two different things. "The exchange refused" comes with the exchange's code: that order or
change was not made. "No answer came from the exchange" and "The exchange gave no final result" mean that nobody knows yet: the order or
change may have gone through all the same. Look at your positions on the exchange's screen first, then run again. If the result of an order stays
unknown, the program writes a STOP file and refuses new runs. The Run screen then shows the box **One order has no final result**:

1. Look at your positions and your order list on the exchange's screen. The box shows the contract, side, quantity and the order's number.
2. Press **I have looked. Ask the exchange for this order again and go on**. For Demo and Live, type the confirmation line first, as always.
   If the order was filled, the program counts it and does not send it again.
3. Only if the run stops again and the exchange's order list does not show the order: type the order's number and press **The order is
   not in the exchange's order list: it never arrived**. This sends nothing. Then use the button of step 2 again. If the order did
   arrive and you press this anyway, you can end up with a double position.

With your own targets, the targets must be for the current cut and inside the run window, as for every run. The first button never
removes a STOP file with another reason (daily loss limit, your own stop). After the program was killed, lock files can remain: see
[LIVE.md](LIVE.md).

History and Home select the latest run by its UTC start time, regardless of mode or filename.
Older logs use file modification time when no start timestamp exists. History shows recent requests,
skips, stops and request errors. Requests are not confirmed fills.
The Type column tells an opening run from Close hedge, and the Result column tells a finished run from a refusal.
Paper runs write no log, so they never appear. Runs refused before an event log is opened may have no row. **Open state folder** shows the files.
Daily schedule commands do not create a schedule; automated operation requires fresh targets,
your own failure alerts and, for Live or Demo, a confirmation the app wrote for exactly the current
settings: change any setting and the scheduled run refuses until you confirm again in the app. The Windows program shows its own
EXE command with --schedule; the source app shows Python. The program refuses another run for the
same account even from a different state folder. Read APP.md and LIVE.md before using it.

## Files, deletion and uninstall

Windows saved keys are in `%USERPROFILE%\.noahedge\keys\<venue>-<slot>.bin`, encrypted for the current
Windows user with DPAPI. Copying them to another Windows user does not make them usable there.
Use **Delete slot** or **Delete saved keys** to remove them, or delete those files with the app closed.
Deleting a local key does not revoke it at the exchange. Revoke it at the exchange when necessary.
Deletion does not securely erase backups or storage media.

The default license is `%USERPROFILE%\.noahedge\license.json`. A previously configured
`KIT_LICENSE_FILE` uses its specified location instead. Settings (`app.ini`), targets (`targets.json`),
confirmation, STOP, locks and account/run state are in the selected state folder. Runner event logs
are under its `logs` folder; reviewed read-only input copies under `snapshots`; run summaries under `runs`, with daily CSVs alongside them. Default state
folders are `%USERPROFILE%\.noahedge\state\<venue>`. Keys and state use separate folders. The app's
redacted output is held in memory; it does not create another app output log. Logs may still be private
account information: review them before sharing. Account lock files also live under
`~/.noahedge/locks/`. Normal runs release them; a crash may leave one behind. Inspect running
processes and reconcile the exchange before removing account or state locks. Locks apply only
to this OS user on this computer, not another user or machine. Close the app before deleting files, and preserve
recovery evidence until you have reconciled open positions and uncertain orders at the exchange.

To uninstall, close the app after any run finishes, remove any scheduled task you created, delete the
extracted program folder, and delete `~/.noahedge` (`%USERPROFILE%\.noahedge` on Windows). Also remove
custom state folders or a custom license location if you used them. Revoke exchange keys separately.
Uninstalling does not close positions or cancel orders. There is no installer or program registration
to remove. Keep any records you need before deleting logs and state.

macOS/Linux users retain the Python browser mode described in [APP.md](APP.md). Their saved keys are
protected by owner-only file permissions, not encrypted with DPAPI.

The interface uses the **Noah Edge** brand and **Crypto Futures Order Kit** sidebar subtitle. The sidebar
remains alongside long pages with sticky navigation. Status labels share one pill style and normal
capitalisation. Light, dark and system themes retain the teal accent.
