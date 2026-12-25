# Noah Edge local app

The app is a friendlier front end for the existing order runner. See [USER_GUIDE.md](USER_GUIDE.md)
for non-programmer Windows instructions. The browser app and order module use Python 3.9 or newer
and the standard library; the optional native window uses pywebview. The Windows program includes
keys, license, settings, targets, runs and history. Paper and Demo need no license.
People who live in South Korea, the United States or the United Kingdom may not run any mode, Paper and Demo included; the full
country and age rule is in [ACCESS.md](ACCESS.md).
Every Dry run and Live run checks the account UID. All access passes stay only in the current process; old disk passes are ignored.

## Open and close

Windows release: extract the complete ZIP and double-click `NoahEdgeKit.exe`. No Python is required.
It defaults to a native window titled **Noah Edge Crypto Futures Order Kit**, 1200x820 with a 1024x700
minimum. Microsoft Edge WebView2 Runtime must be available. This is a one-folder build: keep
`_internal` beside the EXE. The release is not code-signed; follow the source/hash and SmartScreen
instructions in USER_GUIDE.md. The footer displays the version from `kit/__init__.py`.

For Python source, browser mode remains the default. Optional native mode is:

```
python -I -B kit/app/__main__.py --window
```

When the package is installed on the isolated interpreter's path, use:

```
python -I -B -m kit.app --window
```

If pywebview is absent, `--window` prints one line and opens browser mode. A renderer startup failure
is not treated as a missing package; check the WebView2 runtime. Native mode uses the same loopback
server on a background thread, with the same tokenized HTTP URL. It does not enable a `js_api`, debug
tools, file-URL access or pywebview's own HTTP server. Closing asks first during a run; confirming
waits for the child and output collector to finish before shutting down the server. The run may
still send orders while waiting. Cancelling leaves the window open. Quit and idle shutdown also
close the native window. No child is forcibly terminated and no STOP/recovery semantics are changed.

The following launchers, only in the source, open browser mode:

Extract the complete source into a folder you trust. On Windows, double-click `start_app.bat`. On macOS,
double-click `start_app.command` (the distributed file must be executable; if your archive tool strips
that permission, run `chmod +x start_app.command` once in Terminal). Python 3.9+ must already be installed.
Keep the launcher's terminal window open while using the app.

From the kit folder, the equivalent checkout command is:

```
python -I -B kit/app/__main__.py
```

When `kit` is installed on the interpreter's isolated import path, this also works:

```
python -I -B -m kit.app
```

Python's `-I` deliberately excludes the current folder from module lookup. Consequently the exact `-m`
command cannot discover an uninstalled source checkout. The launchers use the file entry point, which
adds only its own resolved kit root to the import path; they keep `-I -B` and require no environment edits.
The kit does not install itself or change your Python installation.

The app binds only to `127.0.0.1`, chooses a free port and opens the default browser. Its initial URL has a
one-time code after `#c=`, never the session token. The page removes the code from the address bar and swaps it
once, over a Host- and Origin-checked POST, for the session token, which JavaScript keeps in memory. A browser's
history or command line therefore holds only a used-up code. Do not share the session URL. Reloading the page
needs a new code; reopen from the launcher if needed. Use **Quit app** when finished. Quit refuses while a run is active. With no active run, the
server exits 15 minutes after the last authenticated browser heartbeat (sent every 30 seconds). Keep the
browser tab open during work; sleeping or heavily throttled tabs may miss heartbeats.
Quit and the idle timeout set the closing flag under the same action lock before starting shutdown.
Run requests already waiting for that lock are refused once closing starts. Active runs still prevent
browser Quit and idle shutdown; the native close confirmation and wait behavior above are unchanged.

## Screens

1. **Home** explains the kit and shows the exchange, saved slots, license and last run. The kit has one
   built-in strategy, Basis (BTC/ETH carry), and also runs your own targets. No
   profit is promised. You can lose more than you deposit. There are no stop orders or monitoring between
   daily runs. Independent software; no exchange endorsement.
2. **Exchange & keys** offers Binance USD-M and Bybit USDT linear. OKX and Bitget are coming soon and cannot
   be selected. Save each slot separately. Fields are password fields with show/hide controls and clear
   after saving. A saved slot shows only its status and the last four characters of the key ID. No endpoint
   returns saved keys or secrets. **Test connection** reads the UID through the existing gate/adapter code (for the demo key: only the demo
   account, no UID); **Copy UID** copies that displayed ID. A UID read alone is not access approval. Production trading-key
   checks warn if withdrawal permission is enabled or cannot be verified; the default execution rail
   refuses it. No check places orders. Exchange/API availability can still make a check fail.
3. **License** shows the signature/date status, UTC end date and UID count, plus a wrong-account status
   after a production connection test detects it. A valid signature alone does not establish account
   eligibility; every Dry run and Live run uses the access check. Paper and Demo need no license. Import your signed JSON file here. Bad
   signatures, invalid schemas, expired licenses and licenses not currently covering the selected exchange
   are refused before replacing the destination. A rejected import preserves any existing license.
   The signature and schema are checked by `kit/gate.py` itself, using its fixed public key, in a separate
   local process. There is no alternative license path or skip flag. The destination is `KIT_LICENSE_FILE`
   if already configured, otherwise `~/.noahedge/license.json`. Holder aliases from license files are never
   displayed. The access panel shows the configured signup link, commission terms, residency restriction
   and one-account warning. **Copy request text** builds text from your exchange, main/sub UIDs, typed
   alias, country and contact address, for you to send to **noahedgebooks@gmail.com**. No email is sent by the app.
   Opening a signup link is an explicit browser navigation outside the app, never an automatic request.
4. **Settings** exposes the main limits, with the remaining CLI settings under **Advanced**. It validates
   through `kit/live/config.py`, saves `app.ini` inside your chosen state folder and displays its exact
   contents. The default folder is `~/.noahedge/state/<venue>`. `~` expands to your home folder; relative
   state paths resolve from the current kit folder and are saved as absolute paths. Relative custom STOP
   paths resolve within the state folder. Keys and state must be in separate, non-overlapping folders.
   The shared settings validator checks the resolved STOP destination for Live and all three mode
   suffixes, both here and in the CLI. STOP cannot target saved keys, account locks, the default or
   configured license, the active INI, targets, snapshots, logs, run summaries or reserved state files
   (including confirmation, state/paper balances, daily output and temporary write files). Symlinks and
   Windows junctions resolving into those locations are refused. Existing destinations must contain
   exactly a kit-written STOP reason: `daily loss limit reached` or `order state unknown`, followed by
   LF or the older Windows CRLF. Other files, directories and hard links are refused without replacing
   them. The engine checks again and creates STOP exclusively, preserving any file that appears after
   validation. Leave the field empty for the unchanged `<state_dir>/STOP` and mode-suffixed defaults.
   A manually created empty STOP still prevents a run, but settings must be saved after removing it;
   only the kit's recognized STOP contents are accepted as an existing destination.
   Select the exchange on the key screen first. Re-selecting a venue reloads `app.ini` and `targets.json`
   from that venue's default state folder, if present. For a custom state folder, enter the settings again;
   the app does not search your disk. No credentials belong in settings or INI files.
5. **Targets** imports JSON or edits a small symbol/weight table, preserving the imported source and cut.
   It checks finite weights, symbol syntax and gross leverage, then saves `targets.json` next to the INI.
   It shows gross weight, count, configured symbol cap, current UTC cut and whether the cut matches.
   Exchange availability is explicitly unverified until **Check exchange symbols** is pressed. That check
   uses public exchange data and the shared planner, no key. The run repeats current
   account, symbol mapping, clock and execution checks. Do not relabel stale targets. Weights
   are fractions: 0.05 means 5%, not 5. Format only, not a recommendation. An empty target book closes
   managed positions, and omitted managed holdings are closed unless excluded. Review before running.
6. **Run** offers Paper (simulated), Demo (exchange demo, fake money), Dry run (real account checks, no
   orders) and Live (real orders, real money). Paper/Dry run/Live require production environment; Demo
   requires demo environment. Review the exact saved INI and targets on this screen and their SHA-256
   digests. Paper needs no key, Demo needs only the demo key; Dry run and Live
   need the trading key and a license. Live requires the displayed confirmation line (the existing `cfg.confirmation()` plus the
   settings digest) and
   **I understand this sends real orders**. Demo requires its exact DEMO line and a fake-money
   acknowledgement. Changing any settings byte, including symbol maps, exclusions and limits outside
   the original confirmation line, changes the required line and clears the acknowledgement. Changing
   targets clears the acknowledgement too. The run request carries both reviewed digests. A mismatch
   refuses before keys are loaded or a child is launched; reopen Run and review again. Only after
   confirmation does the app write the existing CLI-compatible `LIVE_CONFIRM.txt`: line 1 is the CLI confirmation
   line, line 2 is `settings_sha256=<digest of the reviewed app.ini>`. The child still applies its own
   existing confirmation and license gates. The validated bytes are copied into a unique
   `<state_dir>/snapshots/<random>/` folder and only those files are passed to the child. Files are
   read-only; the folder has an owner-only Windows DACL or POSIX mode 500 (files 400). Snapshots contain
   no credentials and remain as review evidence. Editing the original files after validation cannot
   change that run. Relative paths that would change meaning in a snapshot are refused; save through
   Settings again to make them absolute. Keys are loaded only for the selected mode. The server reports
   the actual running mode on status/output; mode radios are disabled throughout a run. A persistent
   red **LIVE - real orders in progress** banner appears across screens; Demo and Dry run use amber. Output is streamed
   as complete lines, redacted first, with up to 250,000 characters retained in memory. No app output log
   is written; the runner keeps its existing event logs. Exit 0 means done; 1 means refused/stopped (see
   STOP and logs); 3 means not allowed; 4 means could not verify. On every non-zero exit, nothing manages
   open positions until it is fixed. Check the exchange yourself. Read [LIVE.md](LIVE.md) for STOP,
   unknown orders, locks and deliberate recovery; the app never resumes or clears anything by itself.
   When an order has no final result, the headline says so and the Run screen shows a box, **One order has no final result**,
   with the contract, side, quantity and the order's own number. Look at your positions and your order list on the exchange's
   screen first. **I have looked. Ask the exchange for this order again and go on** removes the STOP file, but only one that says
   `order state unknown` (any other STOP stays and is named), and starts the same command as a normal start plus `--resume`.
   **The order is not in the exchange's order list: it never arrived** needs the order's number typed in; it runs
   `--clear-pending <number> --confirm-venue-checked`, sends nothing, and the first button is then the way on. A wrong click here can
   lead to a double position. Both use the reviewed settings and targets, the saved keys and the typed Demo/Live line of a normal
   start. If the order came from Close hedge, the first button goes on with Close hedge. The box also appears after a run that
   stopped in the middle while your targets still have the same cut. It does not remove lock files (see below).
7. **History** summarizes recent state-folder JSONL logs: UTC start time, mode, order
   requests, skips, stops and request errors. Order requests are not fills. Runs refused before event-log
   creation may have no row. History scans log files and shows the latest 100 run summaries sorted
   by their recorded UTC start time; old events without a valid timestamp use file modification time.
   Home uses this same order, regardless of run mode, file name or target cut.
   **Open state folder** opens it in your file manager. **Daily schedule** shows exact, quoted Windows and
   cron commands for the chosen mode. It creates no task. The helper `kit/app/schedule.py` loads saved
   slots and starts the same runner, with credentials only in its child environment and output redacted.
   It never creates a confirmation file: live/demo schedules require line 1 and the line-2 settings digest written by
   the app for exactly the current app.ini, and refuse ("Settings changed since the last reviewed Live/Demo run")
   when any setting changed since. One confirmed run therefore does not arm later runs on different settings.
   Supply fresh current-cut targets yourself; schedule within your configured delay/window, account for
   your scheduler's time zone, leave the app closed and arrange non-zero exit alerts. Do not run two
   state folders against the same account: the engine now refuses it with a per-user account lock.

## Basis in the app

Basis (BTC/ETH carry, [BASIS.md](BASIS.md)) is the default strategy on Binance USD-M; **My own targets** stays
available. Both are choices of the Settings field `strategy`, which is saved in `app.ini` and covered by the
confirmation digest. Basis needs no targets file, so the Targets screen shows "Not used". On Bybit the app shows
"Basis: not available yet on this exchange". The Run screen has a Basis panel with the setup reminder, the checkbox
that lets a Live or Demo run switch Multi-Assets Mode on (`allow_multi_assets_switch`; when it is on the confirmation line
you type ends with ` allow_multi_assets_switch=on`), and the **Close hedge** button with the optional switch-off box.
Close hedge needs the same confirmation line and acknowledgement as Live or Demo. Paper uses the virtual amounts
`paper_btc` and `paper_eth` from Settings and reads no account balances. A new app starts with 0.01 and 0.1,
an example and not a recommendation. The daily schedule commands under History work for Basis too; schedule them once a day after 00:05 UTC.

Basis risks. The coins you hold stay at the exchange, so you carry its custody risk: it can fail or freeze withdrawals. Binance can change collateral haircuts, the list of assets it accepts as collateral, or its Multi-Assets Mode rules at any time. Auto-exchange can convert your collateral coins when the USDT balance of the wallet is negative. Funding can stay negative for long periods, and then the hedge pays instead of receiving. In extreme market moves auto-deleveraging (ADL) can close a short and leave your coins unhedged. API, network or computer failures can leave the hedge incomplete, and the kit checks only when it runs. Multi-Assets Mode shares margin across the whole USD-M wallet. Exposure grows when prices rise, because the shorts follow the coins, so the account earns or pays funding on more than its equity. Fees and taxes apply and can exceed the funding received. We give no performance numbers; there is no live record.

## Key slots and storage

| Slot | Use | Permissions |
|---|---|---|
| verify | Separate production key that shows your UID for an access request; no run needs it | Reading only; IP allowlist. Never trading or withdrawals. The kit does not verify that this key is read-only. |
| trading | Production Dry run and Live (license needed); account approval binds this exact key | Trading only; never withdrawals; IP allowlist, ideally a dedicated sub-account. |
| demo | Fake-money exchange orders, no license | Demo credentials only. Never paste a production trading key here. |

Demo connection testing reads the demo account with the demo key, on the demo host only, and shows no UID.
Binance demo keys cannot withdraw real funds and the demo host has no permission read, so the Binance
adapter reports "no withdrawal permission" for demo and the default rail passes. The app refuses to save
production settings with the withdrawal rail off. Bybit IOC remains disabled. The app cannot turn an unverified adapter contract into a verified one.

Saved files live outside the kit and state folders:

- **Windows:** `~/.noahedge/keys/<venue>-<slot>.bin`, encrypted with current-user DPAPI through
  `CryptProtectData`/`CryptUnprotectData`, with app-specific entropy. They cannot be decrypted by merely
  copying them to another Windows account. There is no machine-scope encryption flag or plaintext fallback.
- **macOS/Linux:** `~/.noahedge/keys/<venue>-<slot>.json`, file mode **600** inside a folder with mode **700**.
  These files are **protected by file permissions, not encrypted**. Saved files with broader permissions
  are refused. Other software running as your user can read them.

**Delete slot** removes that slot's file. **Delete saved keys** removes all three saved slots for both
available exchanges. You may also remove these files yourself while the app is closed. Deletion does not
revoke keys at the exchange and is not secure erasure of backups or storage media. Revoke at the exchange
if necessary. Never send API credentials, license files or private account details in public issues.

## Security and limits

All API calls need the random 32-byte session token in `X-Kit-Token`. Host is restricted to
`127.0.0.1:<port>` or `localhost:<port>`. POST also requires the same Origin, JSON content type and a body
of at most 1 MB, including license import. At most eight concurrent handlers are admitted before
threads are created; additional connections are closed. Every request has a 15-second socket inactivity
timeout and a 20-second absolute connection deadline covering its request line, headers, body and
response. The deadline shuts down the socket; it does not cancel an authenticated action or an order
run already in progress. Static files are served from a fixed allowlist, including the SVG favicon
(the same mark as the packaged app icon) and the conventional favicon.ico alias.
Every response carries CSP, `nosniff`, `no-referrer` and `no-store`. There are no inline scripts/styles,
CDNs, downloaded fonts, telemetry or update checks. The UI makes only local requests. Explicit checks and
runs use the exchange API calls already provided by the kit. License verification itself is offline.

From source the runner is a `python -I -B` child. In the Windows bundle it is
`NoahEdgeKit.exe --run-cli <unchanged runner arguments>`; license/connection checks and schedule helpers
likewise dispatch through `--worker` and `--schedule`, without opening another GUI. Windowed children
reattach the inherited output pipe before dispatch. The kit/program folder is the working directory.
Credentials are passed
only through the child's existing `KIT_<VENUE>[_DEMO|_VERIFY]_API_*` environment names, never its command
line, INI, targets or app logs. Ambient exchange credentials are removed before adding the required saved
slots. Credential literals and escaped/URL-encoded forms are redacted from child output before display.
Requests and their headers/bodies are not logged. The session token is not a defense against malicious
software already running as your user, a compromised browser or an untrusted copy of the kit. Use the
publisher's official distribution and protect your computer. Existing CLI safety rails remain the final
authority; the app does not promise profitable or safe trading. Read-only snapshots and local locks
protect normal app operation and accidental edits, not malicious software running as the same user.

The engine retains the state-folder lock and adds `~/.noahedge/locks/<account-hash>.lock`, an HMAC of venue,
production/demo environment and verified UID under a random per-user salt (`~/.noahedge/locks/.salt`), so a lock
file name cannot be brute-forced back into the UID. Live and Dry run share the production account lock even
with different keys or state folders. Paper and Demo have no UID check; each uses one
shared local lock name per exchange. CLI, schedules and
pending clearance use the same engine lock before account reads/planning. Normal completion and errors
release it. A crash may leave locks: inspect processes, positions and uncertain orders before removing
either lock. Other OS users or computers are outside this local lock. See LIVE.md for recovery.

The app's tests use synthetic credentials and mocked processes with no sockets or exchange requests.
The loopback listener sets no address reuse and, on Windows, exclusive address use, so no other local
program can share its port. Saved-key slots keep a small harmless note with the last four characters of the key
ID, so listing keys never decrypts one. The run screen has a **Stop future requests** button that writes the
kit's STOP file ("manual stop") for the active run. Windows DPAPI tests run only on Windows; POSIX permissions tests run only on POSIX. Native-window
contracts use a fake webview module. Real native rendering, the frozen EXE, macOS executable-file
handling and real-exchange operation require separate platform verification.
`python -B tests/run_all.py` puts synthetic homes, locks and temporary fixtures under system temp
using `tempfile`, then removes them. The runner snapshots all kit file/folder names before importing
the suites and fails if any new entry remains afterward, including empty folders. The existing release
artifact check also refuses `.pyc` files and `__pycache__` directories.

## Publisher Windows build

Use a separate Windows virtual environment made with python.org Python 3.14 (amd64), then run
`packaging/build_windows.ps1` (in the source) from PowerShell. The script refuses an older Python or OpenSSL and first installs the
hash-pinned list `packaging/requirements-build.txt` in the source. It regenerates the original icon using
only Python's standard library, builds the windowed one-folder spec with UPX disabled, copies the
user documentation, writes `dist/NoahEdgeKit-<version>-windows.zip`, and prints SHA-256 for that ZIP
and `dist/NoahEdgeKit/NoahEdgeKit.exe`. Publish both hashes with the official GitHub release.

Static files, the fixed access public key, and live JSON/disclosure resources use the single
`kit.resources.resource_path()` helper, rooted at `sys._MEIPASS` in the bundle. Runtime state and keys
remain outside those read-only resources. Frozen event hashes bind the executable and shipped JSON/text
resources.
Do not bundle keys, license files, user state or a developer environment.

Before release, test the built folder on a clean Windows account/machine: launch without Python,
check WebView2 behavior, synthetic DPAPI storage, license refusal, worker output pipes, paper output,
close/cancel/wait behavior, schedules, ZIP extraction and the published hashes. The offline tests do not build the
program or open its window. A test build of 1.1.4 was opened, clicked through and closed on Windows 11 on 2026-12-24.
LICENSE.txt allows sharing unmodified copies and names the referral code, as README.md does.

## Interface conventions

The brand is **Noah Edge**, with **Crypto Futures Order Kit** in the sidebar. The full-height sidebar column
keeps its navigation sticky on desktop; narrow screens retain the compact layout. Status pills use
Missing, Needed, Saved, Valid, Expired, Idle, Running and Logs consistently. License and targets use
styled, keyboard-accessible file inputs with the selected filename. Teal accents, cards, spacing and
light/dark/system themes remain. In the Windows program, Daily schedule shows the program executable
with `--schedule`; source mode shows the isolated Python helper command. No task is created.
