"use strict";
(() => {
  // Session credentials stay in this closure. Never store them in browser storage.
  // The launch URL carries a one-time code (not the token); the server swaps it for the token once.
  const code = new URLSearchParams(location.hash.slice(1)).get("c") || "";
  let token = "";
  history.replaceState(null, "", location.pathname);
  const $ = id => document.getElementById(id);
  let state, lastLimits, pendingLimits = null, busy = false, pollTimer, theme = "system", targetSaved = false, deleteTimer = null;
  const names = {binance_um: "Binance USD-M", bybit_linear: "Bybit USDT linear", basis: "Basis (BTC/ETH carry)", targets: "My own targets"};
  const titles = {home: "Home", keys: "Exchange & keys", license: "License", settings: "Settings", targets: "Targets", run: "Run", history: "History"};
  const fields = {
    venue: ["Exchange", "Choose the exchange in Exchange & keys."],
    environment: ["Environment", "Production for Paper, Dry run and Live; demo for exchange Demo. Keep each account/environment in a separate state folder."],
    state_dir: ["State folder", "Settings, targets, logs and STOP files. Separate from saved keys. Use a separate folder per account/environment."],
    max_gross_usdt: ["Maximum gross exposure (USDT)", "Total planned long plus short exposure; targets are scaled down to this cap."],
    max_gross_leverage: ["Maximum gross weight", "Refuses the sum of absolute weights above this value. 1.0 means 100% of equity."],
    max_order_usdt: ["Maximum opening order (USDT)", "Limits each non-reducing leg. Reductions are exempt."],
    max_orders_per_run: ["Maximum order requests per run", "Includes resends; the runner stops at this cap."],
    max_symbols: ["Maximum symbols", "1 to 49, counting positions, dust, open and conditional orders."],
    daily_loss_limit_pct: ["Daily loss limit (%)", "Positive, up to 100. Loss since the previous completed run; breach writes STOP. No monitoring between runs."],
    order_type: ["Order type", "Market has no price guarantee. IOC sends a limit that cannot rest; Bybit IOC remains disabled."],
    max_slippage_bp: ["Slippage limit (basis points)", "Positive and below 10000. IOC price distance only; market orders have no price guarantee."],
    cut_utc: ["Daily cut (UTC)", "HH:MM, such as 00:00. Targets must use this exact UTC minute."],
    exclude_symbols: ["Excluded symbols", "Comma-separated names. These positions are never traded or closed."],
    host: ["API host", "Leave blank for the exchange default. Only the existing fixed allowlist is accepted."],
    broker_tag: ["Broker attribution", "On/off. Placeholder IDs send nothing. Off does not stop referral commission."],
    capital_usdt: ["Capital allowance (USDT)", "Leave blank for equity. A value can only lower the capital used."],
    cap_rescale: ["Rescale after symbol trimming", "Default off. On rescales the retained weights after trimming to the symbol cap."],
    allow_partial_book: ["Allow a partial book", "Default off: a non-zero target that cannot be mapped refuses the run. On: such targets are skipped. Either way, every managed position missing from your targets is closed unless listed in Excluded symbols."],
    max_clock_offset_ms: ["Maximum clock offset (ms)", "Positive integer, at most 500. Slow time reads also refuse."],
    kill_switch_file: ["Custom STOP path", "Leave empty for STOP in the state folder. Paper/dry/demo append their mode suffix."],
    max_late_min: ["Run window (minutes)", "1 to 120 after the UTC cut. Stale targets refuse; missed days are not caught up."],
    refuse_withdraw_permission: ["Refuse withdrawal permission", "Keep on. Enabled or unverifiable withdrawal permission refuses private modes. Never enable withdrawals on a key."],
    run_delay_s: ["Delay after cut (seconds)", "Non-negative integer, within the run window. Allows cut-time funding to belong to the old holdings."],
    taker_fee_bp: ["Paper fee (basis points)", "Simulated fee on fill notional. Zero or higher."],
    half_spread_bp: ["Paper half-spread (basis points)", "Simulated adverse fill distance from mark. Zero or higher."],
    paper_equity_usdt: ["Starting paper balance (USDT)", "Positive. Applies only to a new simulated account."],
    symbol_map: ["Explicit symbol mappings (JSON object)", "Exact symbol-to-symbol mappings, such as {}. Cross-venue multiplier names need explicit mapping."],
    strategy: ["Strategy", "Basis (BTC/ETH carry) holds BTC and ETH in your Binance USD-M futures wallet and shorts the same amount; it exists on Binance USD-M only. My own targets runs the weights from the Targets screen. One strategy per account."],
    allow_multi_assets_switch: ["Let a Live or Demo run switch Multi-Assets Mode on", "Basis only. Off: the kit refuses until you turn Multi-Assets Mode on yourself in the Binance futures settings. On: a Live or Demo run may switch it on once. Multi-Assets Mode makes everything in the USD-M wallet one shared margin pool. A dry run never switches it."],
    paper_btc: ["Paper: virtual BTC amount", "Basis Paper only. The first amount is an example, not a recommendation. Type the BTC you imagine holding in the futures wallet; the kit shows the hedge it would place and today's funding estimate."],
    paper_eth: ["Paper: virtual ETH amount", "Basis Paper only. Same for ETH; the first amount is an example, not a recommendation."]
  };
  const mainFields = ["venue", "environment", "strategy", "state_dir", "paper_btc", "paper_eth", "allow_multi_assets_switch", "max_gross_usdt", "max_gross_leverage", "max_order_usdt", "max_orders_per_run", "max_symbols", "daily_loss_limit_pct", "order_type", "max_slippage_bp", "cut_utc", "exclude_symbols"];
  const booleans = ["broker_tag", "cap_rescale", "allow_partial_book", "refuse_withdraw_permission", "allow_multi_assets_switch"];
  const integers = ["max_orders_per_run", "max_symbols", "max_clock_offset_ms", "max_late_min", "run_delay_s"];

  function node(tag, text, cls) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (cls) el.className = cls;
    return el;
  }
  function notice(text, error = false) {
    $("notice").textContent = text;
    $("notice").className = error ? "error" : "";
    $("notice").hidden = false;
  }
  async function openSession() {
    const response = await fetch("/api/session", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({code}), cache: "no-store"});
    const result = await response.json();
    if (!response.ok || result.error) throw new Error(result.error || "The local request failed");
    token = result.token;
  }
  async function api(path, data) {
    const options = {headers: {"X-Kit-Token": token}, cache: "no-store"};
    if (data !== undefined) {
      options.method = "POST";
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(data);
    }
    const response = await fetch("/api/" + path, options);
    const result = await response.json();
    if (!response.ok || result.error) throw new Error(result.error || "The local request failed");
    return result;
  }
  function action(fn, quiet = false) {
    return async event => {
      if (event) event.preventDefault();
      if (busy) {
        if (!quiet) notice("Still working on the previous step. Wait a moment, then click again.");
        return;
      }
      busy = true;
      document.body.classList.add("busy");
      $("session-status").textContent = "Working...";
      try { await fn(event); } catch (error) { notice(error.message, true); }
      finally {
        busy = false;
        document.body.classList.remove("busy");
        if ($("session-status").textContent === "Working...") $("session-status").textContent = "Local only";
      }
    };
  }
  function pill(id, text, kind) {
    $(id).textContent = text;
    $(id).className = "pill " + kind;
  }
  function show(screen) {
    document.querySelectorAll(".screen").forEach(el => { el.hidden = el.id !== screen; });
    document.querySelectorAll("[data-screen]").forEach(el => {
      if (el.dataset.screen === screen) el.setAttribute("aria-current", "page");
      else el.removeAttribute("aria-current");
    });
    $("page-title").textContent = titles[screen];
    $("main").focus();
    if (screen === "history") action(loadHistory, true)();
    if (screen === "run") action(refresh, true)();
  }
  document.querySelectorAll("[data-screen]").forEach(el => el.addEventListener("click", () => show(el.dataset.screen)));
  document.querySelectorAll("[data-go]").forEach(el => el.addEventListener("click", () => show(el.dataset.go)));

  function applyTheme() {
    if (theme === "system") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.dataset.theme = theme;
    $("theme").textContent = "Theme: " + theme;
  }
  try { const saved = localStorage.getItem("kit-theme"); if (["system", "light", "dark"].includes(saved)) theme = saved; } catch (_) { /* Storage can be disabled. */ }
  applyTheme();
  $("theme").addEventListener("click", () => {
    theme = ["system", "light", "dark"][(["system", "light", "dark"].indexOf(theme) + 1) % 3];
    applyTheme();
    try { localStorage.setItem("kit-theme", theme); } catch (_) { /* Theme still works for this session. */ }
  });

  function renderSettings() {
    $("settings-main").replaceChildren(); $("settings-advanced").replaceChildren();
    Object.entries(fields).forEach(([key, [title, help]]) => {
      const label = node("label", title);
      let input;
      const choices = key === "venue" ? ["binance_um", "bybit_linear"] : key === "environment" ? ["production", "demo"] : key === "order_type" ? ["market", "ioc"] : key === "strategy" ? ["basis", "targets"] : booleans.includes(key) ? ["on", "off"] : null;
      if (choices) {
        input = node("select");
        choices.forEach(value => { const opt = node("option", names[value] || value); opt.value = value; input.append(opt); });
      } else {
        input = node(key === "symbol_map" ? "textarea" : "input");
        if (input.tagName === "INPUT") input.type = "text";
      }
      input.id = "cfg-" + key;
      const value = state.settings[key];
      input.value = key === "symbol_map" ? JSON.stringify(value) : booleans.includes(key) ? (value ? "on" : "off") : key === "exclude_symbols" ? value.join(",") : value == null ? "" : value;
      if (key === "venue") input.disabled = true;
      if (integers.includes(key)) input.inputMode = "numeric";
      label.append(input, node("small", help));
      if (pendingLimits && key in pendingLimits) label.append(node("small", "Suggested by the last refused run: " + pendingLimits[key]));
      $(mainFields.includes(key) ? "settings-main" : "settings-advanced").append(label);
    });
    applyPendingLimits();
    // Demo and production must not share a state folder: move the default folder with the environment.
    $("cfg-environment").addEventListener("change", () => {
      const folder = $("cfg-state_dir"), base = state.default_state_dir;
      if ($("cfg-environment").value === "demo" && folder.value === base) folder.value = base + "-demo";
      else if ($("cfg-environment").value === "production" && folder.value === base + "-demo") folder.value = base;
    });
    $("ini-path").textContent = state.ini || "Save settings to generate the file.";
    $("ini-preview").textContent = state.ini_text || "";
  }
  function applyPendingLimits() {
    // Suggested limits survive the page rebuilding the form after a run; they are never saved automatically.
    if (!pendingLimits) return;
    Object.entries(pendingLimits).forEach(([key, value]) => {
      const field = $("cfg-" + key);
      if (field && !(Number(field.value) >= Number(value))) field.value = value;
    });
  }
  function readSettings() {
    const result = {};
    Object.keys(fields).forEach(key => {
      const value = $("cfg-" + key).value;
      result[key] = key === "symbol_map" ? JSON.parse(value) : booleans.includes(key) ? value === "on" : value;
    });
    return result;
  }
  $("settings-form").addEventListener("submit", action(async () => {
    const previousFolder = state.settings.state_dir;
    const saved = await api("settings", readSettings());
    pendingLimits = null;
    await refresh();
    if (previousFolder !== state.settings.state_dir) loadSavedTargets();
    $("ini-preview").textContent = saved.ini;
    notice("Settings validated and saved. Review the exact INI below.");
    clearConfirmation();
  }));

  function keySlots() {
    $("key-slots").replaceChildren();
    const help = {
      verify: ["Read-only production key", "Enable reading only; restrict it to your IP. Used to show your UID for an access request. Paper and Demo do not need it. The kit does not verify this key's read-only permission; never grant trading or withdrawals."],
      trading: ["Production trading key", "Enable trading only, never withdrawals. Use an IP allowlist and ideally a dedicated sub-account. Dry run and Live check this exact key's account."],
      demo: ["Demo key", "Fake-money exchange credentials only. Demo needs no license."]
    };
    Object.entries(help).forEach(([slot, [title, text]]) => {
      const form = node("form", undefined, "card");
      const heading = node("div", undefined, "section-title");
      const saved = state.keys[slot];
      heading.append(node("h2", title), node("span", saved.saved ? "Saved" : "Missing", "pill " + (saved.saved ? "green" : "amber")));
      form.append(heading, node("p", text, "muted"));
      if (saved.saved) form.append(node("p", "Key ID ending " + saved.last4, "muted"));
      const grid = node("div", undefined, "form-grid");
      const inputs = {};
      ["key", "secret"].forEach(kind => {
        const label = node("label", kind === "key" ? "API key ID" : "API secret");
        const row = node("span", undefined, "key-field");
        const input = node("input");
        input.type = "password"; input.autocomplete = "off"; input.required = true;
        input.id = slot + "-" + kind; input.spellcheck = false;
        label.htmlFor = input.id;
        inputs[kind] = input;
        const toggle = node("button", "Show", "secondary"); toggle.type = "button";
        toggle.setAttribute("aria-label", "Show " + title + " " + kind);
        toggle.addEventListener("click", () => {
          input.type = input.type === "password" ? "text" : "password";
          toggle.textContent = input.type === "password" ? "Show" : "Hide";
          toggle.setAttribute("aria-label", toggle.textContent + " " + title + " " + kind);
        });
        row.append(input, toggle); label.append(row); grid.append(label);
      });
      form.append(grid);
      const buttons = node("div", undefined, "actions");
      const save = node("button", "Save keys"); save.type = "submit";
      const test = node("button", "Test connection", "secondary"); test.type = "button";
      const remove = node("button", "Delete slot", "secondary"); remove.type = "button";
      const connection = node("p", "", "muted");
      const copy = node("button", "Copy UID", "secondary"); copy.type = "button"; copy.hidden = true;
      test.disabled = !saved.saved;
      test.addEventListener("click", action(async () => {
        connection.textContent = "Checking the exchange; this may take a moment...";
        let result;
        try { result = await api("connection", {slot}); }
        catch (error) { connection.textContent = "Test failed: " + error.message; throw error; }
        const covered = ({verified: "yes, this account is covered by your license", "wrong account": "no, this UID is not in your license",
          "license needed": "not checked, no license is imported yet", "could not verify": "could not be verified; check license, connection and clock"})[result.account];
        connection.textContent = (result.uid ? "UID: " + result.uid + ". " : "") + result.warning + (covered ? " License covers this account: " + covered + "." : "");
        notice("Connection test finished. Connection reads do not grant access; every Dry run and Live run checks the license.");
        copy.hidden = !result.uid;
        copy.onclick = action(async () => { await copyText(result.uid); });
        state.license = (await api("status")).license;
        renderSummary();
      }));
      remove.addEventListener("click", action(async () => { await api("keys/delete", {slot}); await refresh(); notice("Saved slot deleted."); }));
      form.addEventListener("submit", action(async () => {
        try { await api("keys/save", {slot, key: inputs.key.value, secret: inputs.secret.value}); }
        finally { inputs.key.value = ""; inputs.secret.value = ""; }
        await refresh(); notice("Keys saved. Only the last four characters of the key ID are displayed.");
      }));
      buttons.append(save, test, remove, copy); form.append(buttons, connection); $("key-slots").append(form);
    });
  }
  document.querySelectorAll("[data-venue]").forEach(el => el.addEventListener("click", action(async () => {
    await api("exchange", {venue: el.dataset.venue}); targetSaved = false; await refresh(); loadSavedTargets(); clearConfirmation();
    notice("Exchange selected. Settings and targets belong to this state folder.");
  })));
  function resetDelete() { clearTimeout(deleteTimer); deleteTimer = null; $("delete-keys").textContent = "Delete saved keys (all exchanges and slots)"; }
  $("delete-keys").addEventListener("click", action(async () => {
    if (!deleteTimer) {
      $("delete-keys").textContent = "Click again within 5 seconds to delete ALL saved keys";
      deleteTimer = setTimeout(resetDelete, 5000);
      return;
    }
    resetDelete();
    await api("keys/delete", {slot: "all"}); await refresh(); notice("All saved key slots deleted. Exchange keys are not revoked.");
  }));

  async function readJSONFile(input, raw = false) {
    const file = input.files[0];
    if (!file) throw new Error("Choose a JSON file");
    $(input.id.replace("-file", "-filename")).textContent = file.name;
    if (file.size > 1048576) throw new Error("File is larger than 1 MB");
    try { const text = await file.text(); return raw ? text : JSON.parse(text); }
    catch (_) { throw new Error("The file is not valid JSON. Check its format; no file contents are displayed."); }
    finally { input.value = ""; }
  }
  $("license-file").addEventListener("change", action(async () => {
    const license = await readJSONFile($("license-file"), true);
    notice("Checking the license; this can take a few seconds...");
    await api("license/import", {license}); await refresh(); notice("License signature verified and file saved. Every Dry run and Live run still checks account eligibility.");
  }));
  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); notice("Copied to clipboard. Windows clipboard history may keep copied text; clear it if you use that feature."); }
    catch (_) { notice("Clipboard is unavailable. Select and copy the displayed text manually."); }
  }
  $("request-form").addEventListener("submit", action(async () => {
    const text = "Access request\nExchange: " + names[state.venue] + "\nMain UID: " + $("request-main").value +
      "\nSub-account UIDs: " + ($("request-subs").value || "None") + "\nHolder alias: " + $("request-alias").value +
      "\nCountry I live in: " + $("request-country").value + "\nContact address: " + $("request-contact").value + "\nI signed up through the publisher's link and made one trade.\n" +
      (state.venue === "binance_um" ? "I will attach proof of main-account membership for any listed sub-accounts.\n" : "") + "No API credentials included.";
    $("request-preview").value = text;
    await copyText(text);
  }));

  function currentCut() {
    const date = new Date();
    const [h, m] = state.settings.cut_utc.split(":").map(Number);
    date.setUTCHours(h, m, 0, 0);
    return date.toISOString().replace(".000Z", "Z");
  }
  function row(symbol = "", weight = "") {
    const tr = node("tr");
    [symbol, weight].forEach((value, index) => {
      const td = node("td"); const input = node("input"); input.value = value;
      input.setAttribute("aria-label", index ? "Target weight (fraction)" : "Target symbol");
      if (index) input.inputMode = "decimal";
      input.addEventListener("input", () => { targetSaved = false; pill("badge-targets", "Needed", "amber"); });
      td.append(input); tr.append(td);
    });
    const td = node("td"); const remove = node("button", "Remove", "secondary");
    remove.addEventListener("click", () => { tr.remove(); targetSaved = false; pill("badge-targets", "Needed", "amber"); });
    td.append(remove); tr.append(td); $("target-rows").append(tr);
  }
  function loadSavedTargets() {
    $("target-rows").replaceChildren();
    const targets = state.targets;
    $("target-cut").value = targets ? targets.cut : currentCut();
    $("target-source").value = targets ? targets.source : "my-own-targets";
    if (targets) Object.entries(targets.weights).forEach(([s, w]) => row(s, w));
    targetSaved = !!targets;
    pill("badge-targets", targetSaved ? "Saved" : "Needed", targetSaved ? "green" : "amber");
  }
  function readTargets() {
    const weights = {};
    $("target-rows").querySelectorAll("tr").forEach(tr => {
      const [symbol, weight] = tr.querySelectorAll("input");
      const key = symbol.value.trim();
      if (!key || Object.prototype.hasOwnProperty.call(weights, key) || !weight.value.trim()) throw new Error("Enter one unique symbol and a finite weight per row");
      // Keep the entered decimal string; the shared Python validator handles finiteness.
      weights[key] = weight.value.trim();
    });
    return {cut: $("target-cut").value, source: $("target-source").value, weights};
  }
  ["target-cut", "target-source"].forEach(id => $(id).addEventListener("input", () => { targetSaved = false; pill("badge-targets", "Needed", "amber"); }));
  $("add-row").addEventListener("click", () => row());
  $("current-cut").addEventListener("click", () => { $("target-cut").value = currentCut(); targetSaved = false; pill("badge-targets", "Needed", "amber"); });
  $("targets-file").addEventListener("change", action(async () => {
    const text = await readJSONFile($("targets-file"), true);
    const result = await api("targets", {file: text});
    await refresh(); loadSavedTargets();
    $("target-validation").textContent = JSON.stringify(result, null, 2);
    notice("Targets validated and saved. Review the source, cut and weights before running.");
  }));
  async function saveTargets() {
    const result = await api("targets", readTargets());
    $("target-validation").textContent = JSON.stringify(result, null, 2);
    targetSaved = true; pill("badge-targets", "Saved", "green");
    await refresh();
    notice("Targets saved. Exchange symbol availability and the execution window are checked again at run time.");
  }
  $("save-targets").addEventListener("click", action(saveTargets));
  $("check-targets").addEventListener("click", action(async () => {
    if (!targetSaved) await saveTargets();
    const result = await api("targets/check", {});
    $("target-validation").textContent += "\n" + JSON.stringify(result, null, 2);
  }));

  function mode() { return document.querySelector('input[name="mode"]:checked').value; }
  function isBasis() { return state.settings.strategy === "basis" && state.venue === "binance_um"; }
  function clearConfirmation() { $("confirmation").value = ""; $("understand").checked = false; updateRun(); }
  function updateRun() {
    if (!state) return;
    document.querySelectorAll('input[name="mode"]').forEach(el => {
      el.disabled = state.active;
      if (state.active) el.checked = el.value === state.running_mode;
    });
    const selected = mode(), confirm = selected === "live" || selected === "demo";
    const basis = isBasis();
    $("basis-panel").hidden = !basis;
    $("basis-unavailable").hidden = !(state.settings.strategy === "basis" && state.venue !== "binance_um");
    $("targets-basis-note").hidden = !basis;
    $("targets-card").hidden = basis;
    $("stop-button").hidden = !state.active;
    $("basis-schedule").hidden = !basis;
    $("schedule-targets-text").hidden = basis; $("schedule-cron-hint").textContent = basis ? "6 0 * * *" : "1 0 * * *";
    $("allow-switch").checked = !!state.settings.allow_multi_assets_switch;
    $("allow-switch").disabled = state.active;
    if (basis) pill("badge-targets", "Not used", "neutral");
    const banner = $("run-banner");
    banner.hidden = !state.active;
    banner.className = state.running_mode === "live" ? "red" : "amber";
    banner.textContent = ({live: "LIVE - real orders in progress", demo: "DEMO - fake-money orders in progress",
      dry: "DRY RUN - real account checks in progress; no orders", paper: "PAPER - simulated run in progress"})[state.running_mode] || "";
    pill("badge-run", state.active ? "Running" : "Idle", state.active ? (state.running_mode === "live" ? "red" : "amber") : "neutral");
    $("confirm-panel").hidden = !confirm;
    $("confirm-line").textContent = state.confirmation;
    $("understand-text").textContent = selected === "live" ? "I understand this sends real orders" : "I understand this sends exchange demo orders with fake money";
    $("run-button").textContent = state.active ? "Run in progress..." : (basis ? "Run Basis " : "Run ") + ({dry: "dry run", live: "live (real money)", demo: "demo", paper: "paper"}[selected]);
    const environmentOK = state.settings.environment === (selected === "demo" ? "demo" : "production");
    const confirmed = !confirm || ($("confirmation").value === state.confirmation && $("understand").checked);
    const closeLine = state.confirmation + ($("switch-off").checked ? " switch_off=on" : "");
    const closeConfirmed = !confirm || ($("confirmation").value === closeLine && $("understand").checked);
    $("close-line-note").hidden = !(confirm && $("switch-off").checked);
    const slotNames = {trading: "production trading", demo: "demo"};
    const missing = ({paper: [], demo: ["demo"], dry: ["trading"], live: ["trading"]})[selected].filter(slot => !state.keys[slot].saved);
    const reason = !state.ini ? "Save settings first." : missing.length ? "Save the " + missing.map(slot => slotNames[slot]).join(" and ") + " key slot first (Exchange & keys)." :
      (!basis && !state.targets_sha256) ? "Save targets first." : !environmentOK ? "Save the matching environment in Settings first." : !confirmed ? "Type the exact confirmation line and tick the box." : "";
    $("run-reason").textContent = state.active ? "" : reason;
    $("run-button").disabled = state.active || !!reason;
    $("close-button").textContent = selected === "dry" ? "Preview close (no orders)" : "Close hedge";
    $("close-button").disabled = state.active || !state.ini || selected === "paper" || !environmentOK || !closeConfirmed;
    // An order without a final result, or a run that stopped in the middle: the two buttons call --resume and --clear-pending.
    const left = state.active ? null : state.left_open[selected];
    $("left-open").hidden = !left;
    if (left) {
      const order = left.order;
      $("left-title").textContent = order ? "One order has no final result" : "The last run stopped before it was finished";
      $("left-order").hidden = $("left-clear").hidden = !order;
      $("left-order").textContent = order ? order.symbol + " | " + order.side + " | quantity " + order.quantity + " | order number " + order.client_id : "";
      $("left-resume").textContent = "I have looked. " + (order ? "Ask the exchange for this order again and go on" : "Go on with this run") + (left.close ? " (Close hedge)" : "");
      $("left-resume").disabled = left.close ? $("close-button").disabled : !!reason;
      $("left-drop").disabled = !!reason || !order || $("left-number").value.trim() !== order.client_id;
    }
    $("run-digests").textContent = "Settings SHA-256: " + (state.settings_sha256 || "Save settings first") + (basis ? "" : "\nTargets SHA-256: " + (state.targets_sha256 || "Save targets first"));
    $("review-settings").textContent = state.ini_text;
    $("review-targets").textContent = state.targets_text;
    $("run-settings").textContent = names[state.venue] + " | " + state.settings.environment + " | gross cap " + state.settings.max_gross_usdt + " USDT | opening order cap " + state.settings.max_order_usdt + " USDT | cut " + state.settings.cut_utc + " UTC. " + (environmentOK ? "" : "Save the matching environment in Settings first.");
    $("quit").disabled = state.active;
  }
  function clearRunScreen() {
    // A refused click must not leave the previous run's result or output on screen.
    $("result").hidden = true; $("limits-box").hidden = true; $("run-error").hidden = true;
    $("output").textContent = "Ready when you are."; $("disclosure-box").hidden = true;
  }
  document.querySelectorAll('input[name="mode"]').forEach(el => el.addEventListener("change", () => { clearRunScreen(); clearConfirmation(); }));
  $("confirmation").addEventListener("input", updateRun); $("understand").addEventListener("change", updateRun);
  $("switch-off").addEventListener("change", updateRun);
  async function startRun(extra) {
    if (!isBasis() && !targetSaved) throw new Error("Save your targets before running. Unsaved target edits are not used.");
    clearRunScreen();
    try { await startRunRequest(extra); }
    catch (error) { $("run-error").textContent = error.message; $("run-error").hidden = false; throw error; }
  }
  async function startRunRequest(extra) {
    const result = await api("run", Object.assign({mode: mode(), settings_sha256: state.settings_sha256,
      targets_sha256: state.targets_sha256, confirmation: $("confirmation").value, understand: $("understand").checked}, extra));
    state.active = result.active; state.running_mode = result.running_mode;
    $("result").hidden = true; clearConfirmation();
    notice("Run started. Output is redacted before it reaches this page.");
    startPolling();
  }
  $("run-button").addEventListener("click", action(() => startRun({})));
  $("close-button").addEventListener("click", action(async () => {
    await startRun({action: "close", switch_off: $("switch-off").checked});
  }));
  $("left-number").addEventListener("input", updateRun);
  $("left-resume").addEventListener("click", action(async () => {
    await startRun(Object.assign({resume: true}, state.left_open[mode()].close ? {action: "close", switch_off: $("switch-off").checked} : {}));
  }));
  $("left-drop").addEventListener("click", action(async () => {
    await startRun({clear_order: $("left-number").value.trim()});
    $("left-number").value = "";
  }));
  $("stop-button").addEventListener("click", async () => {
    try {
      await api("stop", {});
      notice("STOP file written. No further order requests will be sent; open positions and orders stay as they are. Remove the STOP file in the state folder before the next run.");
    } catch (error) { notice(error.message, true); }
  });
  $("allow-switch").addEventListener("change", action(async () => {
    $("cfg-allow_multi_assets_switch").value = $("allow-switch").checked ? "on" : "off";
    await api("settings", Object.assign({}, state.settings, {allow_multi_assets_switch: $("allow-switch").checked}));
    await refresh(); clearConfirmation();
    notice("Saved. This setting is part of the confirmation line, so type the new line before a Live or Demo run.");
  }));
  $("use-limits").addEventListener("click", action(async () => {
    // Fills the three Settings fields (never lower than what is there now); the user still presses Save.
    pendingLimits = Object.assign({}, lastLimits);
    applyPendingLimits();
    renderSettings();
    notice("The three limits are filled in on the Settings screen. Check them and press Save settings; nothing is saved yet.");
  }));
  function showOutput(text) {
    // The long publisher disclosure goes into a closed section; the report or refusal reason stays on top.
    const start = text.indexOf("How the publisher may earn from your trading.");
    const tail = start < 0 ? null : /\n(?:LIVE|DEMO) venue=[^\n]*\n?/.exec(text.slice(start));
    if (tail) {
      const end = start + tail.index + tail[0].length;
      $("disclosure-text").textContent = text.slice(start, end);
      $("disclosure-box").hidden = false;
      $("output").textContent = (text.slice(0, start) + text.slice(end)).trim() || "(see the disclosure section)";
    } else {
      $("disclosure-box").hidden = true;
      $("output").textContent = text;
    }
  }
  async function output() {
    const result = await api("output");
    state.active = result.active;
    state.running_mode = result.running_mode;
    showOutput(result.output || (result.active ? "Starting..." : "Ready when you are."));
    if (result.result) {
      const parts = [node("h2", result.result.text + " (exit " + result.result.code + ")")];
      if (result.result.headline) parts.push(node("p", result.result.headline, "headline"));
      parts.push(node("p", result.result.warning || result.result.note || "Run completed. Review the event logs and account before your next run."));
      $("result").replaceChildren(...parts);
      $("result").hidden = false;
      if (!result.active && pollTimer) notice("Run finished: " + result.result.text + " (exit " + result.result.code + "). See the result and output below.", result.result.code !== 0);
    }
    const limits = result.limits && !result.active ? result.limits : null;
    $("limits-box").hidden = !limits;
    if (limits) {
      lastLimits = limits;
      $("limits-text").textContent = "Suggested limits that would let this hedge run: max_gross_usdt " + limits.max_gross_usdt + ", max_order_usdt " + limits.max_order_usdt + ", max_orders_per_run " + limits.max_orders_per_run + ".";
    }
    updateRun();
    if (!result.active) { clearInterval(pollTimer); pollTimer = null; await refresh(); }
  }
  function startPolling() {
    if (!pollTimer) pollTimer = setInterval(() => output().catch(error => notice(error.message, true)), 1000);
  }
  async function loadHistory() {
    const result = await api("history");
    $("history-rows").replaceChildren();
    result.rows.forEach(record => {
      const tr = node("tr"); [record.time, record.mode, record.type, record.result, record.orders, record.skips, record.stops, record.errors].forEach(value => tr.append(node("td", String(value)))); $("history-rows").append(tr);
    });
    if (!result.rows.length) { const tr = node("tr"); const td = node("td", "No engine event logs in this state folder yet. Paper runs write no log, so they never appear here."); td.colSpan = 8; tr.append(td); $("history-rows").append(tr); }
    state.schedule = result.schedule; renderSchedule();
  }
  function renderSchedule() {
    const item = state.schedule[$("schedule-mode").value];
    $("schedule-windows").textContent = item.windows;
    $("schedule-cron").textContent = item.cron;
    $("schedule-root").textContent = state.kit_root;
  }
  $("schedule-mode").addEventListener("change", renderSchedule);
  $("refresh-history").addEventListener("click", action(loadHistory));
  $("open-state").addEventListener("click", action(async () => { await api("open-state", {}); }));
  $("quit").addEventListener("click", action(async () => {
    await api("quit", {}); clearInterval(pollTimer); clearInterval(heartbeat);
    $("session-status").textContent = "Closed"; notice("App closed. You can close this browser tab.");
    document.querySelectorAll("button").forEach(el => { el.disabled = true; });
  }));

  async function refresh() {
    const next = await api("status");
    if (state && (next.settings_sha256 !== state.settings_sha256 || next.targets_sha256 !== state.targets_sha256)) {
      $("confirmation").value = ""; $("understand").checked = false;
    }
    state = next;
    $("app-version").textContent = "Version " + state.version;
    renderSummary();
    const saved = Object.values(state.keys).filter(k => k.saved).length;
    $("key-protection").textContent = state.key_protection + ". Saved outside the kit under ~/.noahedge/keys/.";
    document.querySelectorAll("[data-venue]").forEach(el => el.setAttribute("aria-pressed", String(el.dataset.venue === state.venue)));
    keySlots(); renderSettings();
    $("signup-link").href = state.signup_links[state.venue]; $("signup-link").textContent = "Sign up with " + names[state.venue];
    $("commission").textContent = state.commission; $("run-disclosure").textContent = state.commission + "\n\n" + state.one_account + "\n\n" + state.residency;
    $("one-account").textContent = state.one_account; $("residency").textContent = state.residency;
    $("state-path").textContent = state.settings.state_dir;
    $("active-setup").textContent = state.settings.environment + " | " + state.settings.state_dir.split(/[\\/]/).slice(-1)[0];
    pill("badge-keys", saved ? "Saved" : "None saved", saved ? "green" : "neutral");
    pill("badge-settings", state.ini ? "Saved" : "Needed", state.ini ? "green" : "amber");
    updateRun(); renderSchedule();
  }
  function renderSummary() {
    const lic = state.license, saved = Object.values(state.keys).filter(k => k.saved).length;
    const licenseLabel = ({valid: "Valid", expired: "Expired"})[lic.status] || "Needed for Dry run and Live";
    $("home-cards").replaceChildren();
    [["Exchange", names[state.venue]], ["Keys saved", saved + " of 3 slots"], ["License", licenseLabel], ["Last run", state.last_run || (state.result ? state.result.text : "No result this session")]].forEach(([title, value]) => {
      const card = node("div", undefined, "card"); card.append(node("h3", title), node("div", value, "card-value"));
      if (title === "License") card.append(node("small", (lic.expiry ? "Ends " + lic.expiry + " UTC | " : "") + lic.uid_count + " UIDs"));
      $("home-cards").append(card);
    });
    $("position-risk").textContent = state.position_risk; $("home-residency").textContent = state.residency;
    $("license-status").replaceChildren(node("p", licenseLabel, "pill " + (lic.status === "valid" ? "green" : "amber")), node("p", "Status: " + lic.status + " | End date: " + (lic.expiry || "Unavailable") + " (UTC) | UIDs: " + lic.uid_count), node("p", lic.account || "Account not checked; every Dry run and Live run verifies access.", "muted"));
    const short = ["valid", "expired"].includes(lic.status) ? licenseLabel : "Dry run / Live";
    pill("badge-license", short, lic.status === "valid" ? "green" : lic.status === "expired" ? "amber" : "neutral");
  }
  const heartbeat = setInterval(() => api("heartbeat", {}).catch(error => notice(error.message, true)), 30000);
  setInterval(() => { $("utc-clock").textContent = new Date().toISOString().slice(0, 19).replace("T", " ") + " UTC"; }, 1000);
  action(async () => {
    if (!code) throw new Error("This tab has no session token. Reopen the app using its launcher; reloading a tab clears its in-memory token.");
    await openSession();
    const initial = await api("status");
    if (!initial.active) await api("exchange", {venue: initial.venue});
    await refresh(); loadSavedTargets();
    if (state.active) startPolling();
    await output();
  })();
})();
