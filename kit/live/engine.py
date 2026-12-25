"""One account, one cut, serialized sends and durable unknown-outcome recovery."""
import csv
import hashlib
import hmac
import json
import os
import re
import sys
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from kit import __version__
from kit.resources import resource_path
from .common import Fill, Order, VenueError, WITHDRAW_REFUSAL, ZERO, atomic, dumps, read_json, tag_summary
from .config import number
from . import plan

DAILY_COLUMNS = ("gross", "cost", "impact", "funding", "net", "turnover", "n_long", "n_short", "funding_cov")
CLOCK_CODES = {"-1021", "50102", "10002", "40005", "40008"}
# Conservative assumptions from the review; official tables were unavailable offline.
# Binance: developers.binance.com/docs/derivatives/usds-margined-futures/error-code
# OKX: www.okx.com/docs-v5/en/ (error codes); Bybit: bybit-exchange.github.io/docs/v5/error
# Bitget: www.bitget.com/api-doc/contract/error-code
UNKNOWN_CODES = {"binance_um": {"-1000", "-1001", "-1006", "-1007"}, "okx_swap": {"50004"},
                 "bybit_linear": {"10000", "10016"}, "bitget_usdtm": {"40010"}, "bitget_uta": {"40010"}}
LOOK_FIRST = "Look at your positions on the exchange's screen first, then run again."
RECOVERY = "The kit wrote a STOP file and keeps this order as open; docs/LIVE.md, Daily operation and recovery, says how to go on."


def no_answer(error, venue):
    """True: nobody knows what the exchange did (time limit, broken connection, server error, unreadable answer). False: it refused."""
    return error.status not in (418, 429) and (
        error.code in ("transport", "http", "response") or error.status in (0, 408) or error.status >= 500 or
        error.code in UNKNOWN_CODES[venue])


def no_answer_text(what):
    return "No answer came from the exchange for %s. It may have gone through all the same. %s" % (what, LOOK_FIRST)


class Stop(ValueError):
    pass


def code_text(error):
    return error.code if error.code[-1:].isdigit() else "HTTP %s" % error.status


def parse_cut(value):
    try:
        cut = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if cut.tzinfo is None or cut.utcoffset().total_seconds() != 0 or cut.second or cut.microsecond:
            raise ValueError()
        return cut
    except (AttributeError, ValueError):
        raise Stop("cut must be an exact UTC minute") from None


SKIP_WORDS = {"venue minimum": "smaller than the exchange's smallest order", "dust": "the rest is smaller than the exchange's smallest order"}


def check_window(cut, now_ms, cfg):
    age = now_ms / 1000 - cut.timestamp()
    if cut.strftime("%H:%M") != cfg.cut_utc or not cfg.run_delay_s <= age <= cfg.max_late_min * 60:
        raise Stop("outside the run window: the targets need the cut %s UTC, and a run starts %d seconds to %d minutes after it. "
                   "To run now, set the daily cut (UTC) in Settings to a minute that has just passed, then save targets with that cut"
                   % (cfg.cut_utc, cfg.run_delay_s, cfg.max_late_min))


def module_hash():
    h = hashlib.sha256()
    if getattr(sys, "frozen", False):
        h.update(Path(sys.executable).read_bytes())
        for p in sorted(resource_path("kit").rglob("*")):
            if p.is_file() and p.suffix in (".json", ".txt"):
                h.update(p.relative_to(resource_path("kit")).as_posix().encode())
                h.update(p.read_bytes())
        return h.hexdigest()
    root = resource_path("kit")
    paths = [p for p in (root / "live").iterdir() if p.suffix in (".py", ".json", ".txt")]
    paths += [root / "gate.py", root / "resources.py"] + list((root / "access").rglob("*"))
    for p in sorted(paths):
        if p.is_file():
            h.update(p.relative_to(root).as_posix().encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def disclosure(cfg, tag):
    from .common import broker_id
    from .config import VENUES
    ids = ", ".join(v + "=" + (broker_id(v) or "none") for v in VENUES)
    return (resource_path("kit/live/disclosure.txt").read_text(encoding="utf-8") +
            "\nConfigured broker IDs: " + ids + "\n" + tag_summary(cfg.venue, cfg.broker_tag, tag) +
            "\n" + cfg.confirmation(tag))


def live_gate(cfg, tag):
    text = disclosure(cfg, tag)
    confirmation = Path(cfg.state_dir) / "LIVE_CONFIRM.txt"
    if not confirmation.is_file() or confirmation.read_text(encoding="utf-8").splitlines()[:1] != [cfg.confirmation(tag)]:
        print(text)
        raise Stop("live/demo confirmation missing or stale")
    return text


def lock_salt(root):
    """Random per-user key for lock file names, so a name cannot be brute-forced back into an account UID."""
    path = root / ".salt"
    if not path.exists():
        temp = root / (".salt-%d.tmp" % os.getpid())
        fd = os.open(str(temp), os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        try:
            os.write(fd, os.urandom(32).hex().encode())
        finally:
            os.close(fd)
        try:
            try:
                os.link(str(temp), str(path))  # Atomic, and never replaces a salt another run just made.
            except FileExistsError:
                pass
            except OSError:
                if not path.exists():
                    os.rename(str(temp), str(path))
        finally:
            if temp.exists():
                temp.unlink()
    return path.read_bytes()


def write_daily(path, cut, row):
    # Rewrite atomically, keyed by cut, so a recovery cannot append the same day twice.
    rows = {}
    p = Path(path)
    if p.exists():
        with p.open(newline="", encoding="utf-8") as f:
            rows = {r["date"]: r for r in csv.DictReader(f)}
    date = cut.strftime("%Y-%m-%d")
    rows[date] = dict(date=date, **row)
    import io
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=("date",) + DAILY_COLUMNS)
    writer.writeheader()
    writer.writerows(rows[k] for k in sorted(rows))
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".csv.part")
    tmp.write_text(out.getvalue(), encoding="utf-8")
    os.replace(tmp, p)


class Engine:
    def __init__(self, cfg, venue, mode="paper", keys_file=None):
        if mode not in ("paper", "dry", "demo", "live"):
            raise ValueError("invalid mode")
        if (mode in ("dry", "live") and not venue.production) or (mode == "demo" and venue.production):
            raise ValueError("mode and environment disagree")
        if mode in ("live", "demo"):
            live_gate(cfg, venue.tag)
        from kit import gate
        production = venue.production
        self.account_uid = gate.verify(cfg.venue, getattr(venue, "credentials", None) if production else None,
                    cfg.state_dir, mode=("live" if mode == "live" else "dry") if production else "paper", keys_file=keys_file,
                    host=cfg.host, max_offset_ms=cfg.max_clock_offset_ms, return_uid=True)
        self.account_environment = "production" if production or mode == "paper" else "demo"
        self.cfg, self.venue, self.mode = cfg, venue, mode
        self.root = Path(cfg.state_dir)
        self.key = cfg.venue + "_" + mode
        self.state_path = self.root / ("state_" + self.key + ".json")
        self.state = read_json(self.state_path, {})
        self.log_path = None
        self.sent = 0
        self.venue.http.before = self.check_stop

    @contextmanager
    def account_lock(self):
        if not isinstance(self.account_uid, str) or not re.fullmatch(r"[0-9]+", self.account_uid):
            raise Stop("verified account UID required for account lock")
        root = Path.home() / ".noahedge" / "locks"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        identity = [self.cfg.venue, self.account_environment, self.account_uid]
        path = root / (hmac.new(lock_salt(root), json.dumps(identity).encode(), hashlib.sha256).hexdigest() + ".lock")
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            raise Stop("another run holds this account lock; check running processes and recovery instructions") from None
        try:
            os.close(fd)
            yield
        finally:
            path.unlink()

    def check_stop(self):
        if self.cfg.stop_file(self.mode).exists():
            raise Stop("kill switch present")

    def kill(self, reason, text=""):
        try:
            self.cfg.validate_stop_paths()
        except ValueError as error:
            raise Stop(str(error)) from None
        p = self.cfg.stop_file(self.mode)
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            with p.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(reason + "\n")
        except FileExistsError:
            pass  # Preserve an existing STOP or a file substituted after validation.
        self.log("stop", reason=reason, **({"text": text} if text else {}))
        raise Stop(text or reason)

    def unknown(self, order, error=None):
        """Stop for good: the result of this order is not known. A refusal and a missing answer are said apart."""
        what = "the order %s (%s)" % (order["symbol"], order["client_id"])
        if error is None:  # it answered, or was only asked later, but gave no final result
            text = "The exchange gave no final result for %s. It may have gone through all the same. %s" % (what, LOOK_FIRST)
        elif no_answer(error, self.cfg.venue):
            text = no_answer_text(what)
        else:
            text = ("The exchange refused %s (code %s), but what became of it could not be confirmed. %s" %
                    (what, code_text(error), LOOK_FIRST))
        self.kill("order state unknown", text + " (order state unknown) " + RECOVERY)

    def log(self, event, **fields):
        if self.log_path is not None:
            payload = json.loads(dumps(dict(event=event, **fields)))
            credentials = getattr(self.venue, "credentials", None)
            if credentials is not None:
                values = {v for v in (credentials.identity, credentials.signing, credentials.phrase) if v}
                forms = values | {dumps(v)[1:-1] for v in values}
                if forms:
                    pattern = re.compile("|".join(re.escape(v) for v in sorted(forms, key=len, reverse=True)))
                    def redact(value):
                        if isinstance(value, str):
                            return pattern.sub("<redacted>", value)
                        if isinstance(value, dict):
                            return {redact(k): redact(v) for k, v in value.items()}
                        if isinstance(value, list):
                            return [redact(v) for v in value]
                        return value
                    payload = redact(payload)
            line = dumps(payload)
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")

    def save(self):
        atomic(self.state_path, self.state)

    def clock(self):
        offset = self.venue.http.sync(self.venue, self.cfg.max_clock_offset_ms)
        self.log("clock", offset_ms=offset)

    def loss(self, equity, reset):
        old = number(self.state["equity"]) if self.state.get("equity") else equity
        if reset:
            self.state["equity"] = str(equity)
            self.save()
        elif old > 0 and equity <= old * (1 - self.cfg.daily_loss_limit_pct / 100):
            self.kill("daily loss limit reached")

    def recover(self):
        pending = self.state.get("pending")
        if pending:
            try:
                fill = self.venue.lookup(pending["symbol"], pending["client_id"])
            except Exception:
                self.unknown(pending)
            # A crashed request might still arrive. Absence is not proof after a process restart.
            if fill is None or not fill.final:
                self.unknown(pending)
            self.log("order_recovered", client_id=pending["client_id"], **asdict(fill))
            self.state["run_turnover"] = str(number(self.state.get("run_turnover", 0)) +
                                             fill.quantity * fill.average * number(self.state.get("pending_contract", 1)))
            self.state.pop("pending", None)
            self.save()

    def clear_pending(self, client_id, confirmed):
        with self.account_lock():
            return self._clear_pending(client_id, confirmed)

    def _clear_pending(self, client_id, confirmed):
        if not confirmed:
            raise Stop("--clear-pending requires --confirm-venue-checked after checking the venue")
        self.root.mkdir(parents=True, exist_ok=True)
        lock = self.root / ("LOCK_" + self.key)
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            raise Stop("account run lock present") from None
        try:
            os.close(fd)
            self.state = read_json(self.state_path, {})
            pending = self.state.get("pending")
            if not pending or pending.get("client_id") != client_id:
                raise Stop("pending client ID does not match")
            self.state["pending_cleared"] = dict(order=pending, venue_checked=True,
                                                  time=datetime.now(timezone.utc).isoformat())
            self.state.pop("pending")
            self.state.pop("pending_contract", None)
            self.save()
        finally:
            lock.unlink()

    def send(self, order, validate=False, contract=Decimal(1)):
        self.check_stop()
        if self.sent >= self.cfg.max_orders_per_run:
            raise Stop("max_orders_per_run reached")
        self.state["pending"] = asdict(order)
        self.state["pending_contract"] = str(contract)
        self.save()  # Write ahead of every possible order request.
        fill, sent = None, asdict(order)
        for attempt in range(2):
            self.check_stop()
            if self.sent >= self.cfg.max_orders_per_run:
                self.unknown(sent, e)
            self.sent += 1
            start = len(self.venue.http.records)
            try:
                fill = self.venue.validate(order) if validate else self.venue.place(order)
                if attempt and not validate and fill.state == "rejected":
                    fill = self.venue.lookup(order.symbol, order.client_id)
                    if fill is None:
                        self.unknown(sent, e)
            except (VenueError, ArithmeticError, AttributeError, LookupError, TypeError, ValueError) as error:
                if isinstance(error, Stop):
                    raise
                # An answer that cannot be read proves nothing about the order.
                e = error if isinstance(error, VenueError) else VenueError(200, "transport")
                silent = no_answer(e, self.cfg.venue)
                self.log("request_failure", status=e.status, code=e.code, answer="none" if silent else "refused")
                if e.status == 418:
                    raise Stop("venue IP ban") from None
                if e.status == 429:
                    # Interruptible waits keep the kill switch responsive.
                    remaining = e.retry_after
                    while remaining > 0:
                        self.check_stop()
                        self.venue.http.sleep(min(1, remaining))
                        remaining -= 1
                if validate:
                    raise Stop("validation request failed; no order was matched") from None
                # A refusal of a resend says nothing about the first request's execution.
                if silent or e.status == 429 or e.code in CLOCK_CODES or attempt:
                    try:
                        fill = self.venue.lookup(order.symbol, order.client_id)
                    except Exception:
                        self.unknown(sent, e)
                    # Only a refused request may be sent again; one without an answer may still arrive.
                    if fill is None and attempt == 0 and not silent and self.cfg.venue != "binance_um":
                        if e.code in CLOCK_CODES:
                            self.clock()
                        continue
                    if fill is None:
                        self.unknown(sent, e)
                else:
                    fill = Fill("rejected", code=e.code, message="venue refused order")
            if fill is not None:
                if not fill.final:
                    self.unknown(sent)
                if fill.state == "rejected":
                    print("The exchange refused the order %s (code %s)." % (order.symbol, fill.code or "not given"))
                self.log("order", **asdict(order), result=asdict(fill), requests=self.venue.http.records[start:])
                self.state["run_turnover"] = str(number(self.state.get("run_turnover", 0)) + fill.quantity * fill.average * contract)
                self.state.pop("pending", None)
                self.save()
                return fill
        self.unknown(sent)

    def run(self, targets, resume=False, reset_loss_reference=False, validate=False):
        with self.account_lock():
            return self._run(targets, resume, reset_loss_reference, validate)

    def _run(self, targets, resume=False, reset_loss_reference=False, validate=False):
        self.check_stop()
        if validate and (self.mode != "dry" or self.cfg.venue != "binance_um"):
            raise Stop("--validate requires Binance dry-run")
        cut = parse_cut(targets.get("cut"))
        source = targets.get("source")
        if not isinstance(source, str) or not source:
            raise Stop("targets require a source")
        text = live_gate(self.cfg, self.venue.tag) if self.mode in ("live", "demo") else ""
        self.root.mkdir(parents=True, exist_ok=True)
        lock = self.root / ("LOCK_" + self.key)
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            raise Stop("account run lock present") from None
        try:
            os.close(fd)
            self.state = read_json(self.state_path, {})
            self.root.joinpath("logs").mkdir(exist_ok=True)
            day = datetime.fromtimestamp(self.venue.http.now(), timezone.utc).strftime("%Y-%m-%d")
            self.log_path = self.root / "logs" / (day + "_" + self.key + ".jsonl")
            tag_text = tag_summary(self.cfg.venue, self.cfg.broker_tag, self.venue.tag)
            print(tag_text)
            self.log("start", started_utc=datetime.now(timezone.utc).isoformat(),
                     version=__version__, module_hash=module_hash(), config=asdict(self.cfg),
                     mode=self.mode, venue=self.cfg.venue, host=self.venue.http.host, broker_tag=tag_text)
            disclosure_hash = hashlib.sha256((__version__ + module_hash() + text).encode()).hexdigest()
            if text and self.state.get("disclosure_hash") != disclosure_hash:
                print(text)
                self.log("disclosure", text=text, disclosure_hash=disclosure_hash)
            self.clock()
            check_window(cut, self.venue.http.timestamp_ms(), self.cfg)
            cut_text = cut.isoformat()
            last = self.state.get("cut")
            if last and parse_cut(last) > cut:
                raise Stop("cut predates last run")
            if last == cut_text and (self.state.get("finished") or not resume):
                raise Stop("cut already attempted; unfinished runs require --resume")
            if self.state.get("pending"):
                if not resume:
                    raise Stop("pending order requires --resume")
                self.recover()
            run_number = self.state.get("run_number", 0) + 1 if last == cut_text else 1
            if run_number > 35:
                raise Stop("at most 35 attempts per cut")
            if self.mode == "paper":
                self.venue.begin(cut_text)
            instruments, marks = self.venue.instruments(), self.venue.marks()
            account = self.venue.account()
            self.log("account", **asdict(account))
            if not account.one_way or not account.supported:
                raise Stop("one-way standard margin account required")
            from . import basis
            basis.targets_conflict(self.venue, account)
            if self.cfg.refuse_withdraw_permission and account.withdraw is not False:
                raise Stop(WITHDRAW_REFUSAL)
            self.loss(number(account.equity), reset_loss_reference)
            initial_equity = number(account.equity)
            planned = plan.build(targets.get("weights"), account, instruments, marks, self.cfg)
            self.log("plan", **{k: [asdict(o) for o in v] if k == "orders" else v for k, v in planned.items()})
            for skip in planned["skips"]:
                self.log("skip", **skip)
                print("Skipped %s: %s" % (skip["symbol"], SKIP_WORDS.get(skip["reason"], skip["reason"])))
            self.state.update(cut=cut_text, run_number=run_number, finished=False,
                              disclosure_hash=disclosure_hash)
            if last != cut_text:
                reference = self.state.get("equity", self.venue.state["metrics"]["baseline"] if self.mode == "paper" else initial_equity)
                self.state.update(run_reference=str(reference), run_turnover="0")
            self.save()
            self.sent = 0
            counted = account.counted()
            for phase in (1, 2, 3):
                if phase == 2 and (self.mode != "dry" or validate):
                    account = self.venue.account()
                    counted = account.counted()
                if phase == 3:
                    self.clock()
                for order in (o for o in planned["orders"] if o.phase == phase):
                    self.check_stop()
                    check_window(cut, self.venue.http.timestamp_ms(), self.cfg)
                    if phase == 3 and self.mode != "dry":
                        # A flip must be fully flat, including a partial or refused close.
                        if order.purpose == "O" and self.venue.account().positions.get(order.symbol, ZERO):
                            self.log("skip", symbol=order.symbol, reason="flip close incomplete")
                            continue
                        if len(counted | {order.symbol}) > self.cfg.max_symbols:
                            self.log("skip", symbol=order.symbol, reason="symbol cap")
                            continue
                    order.client_id = plan.client_id(cut, run_number, order.symbol, order.purpose, order.chunk)
                    if self.mode == "dry" and not validate:
                        self.log("planned_order", **asdict(order))
                        continue
                    fill = self.send(order, validate, instruments[order.symbol].contract)
                    if fill.quantity:
                        counted.add(order.symbol)
            final = self.venue.account()
            equity = number(final.equity)
            previous = number(self.state.get("run_reference", self.state.get("equity", initial_equity)))
            turnover = number(self.state.get("run_turnover", 0))
            counts = dict(n_long=sum(q > 0 for q in final.positions.values()),
                          n_short=sum(q < 0 for q in final.positions.values()))
            row = dict.fromkeys(DAILY_COLUMNS, "")
            row.update(net=equity / previous - 1 if previous > 0 else ZERO,
                       turnover=turnover / previous if previous > 0 else ZERO, **counts)
            if self.mode == "paper":
                row.update(self.venue.daily(previous, turnover))
            differences = {s: q - final.positions.get(s, ZERO) for s, q in planned["targets"].items()}
            summary = dict(cut=cut_text, run_number=run_number, equity=equity, differences=differences,
                           orders_sent=self.sent, daily=row, finished=True)
            stamp = cut.strftime("%Y%m%d%H%M")
            atomic(self.root / "runs" / (stamp + "_" + self.key + ".json"), summary)
            if self.mode != "dry":
                write_daily(self.root / ("daily_" + self.key + ".csv"), cut, row)
            self.state.update(equity=str(equity), finished=True)
            self.save()
            self.log("end", **summary)
            print("%s %s: %d order request%s; equity=%.2f" % (self.cfg.venue, self.mode, self.sent, "" if self.sent == 1 else "s", equity))
            return summary
        except Exception:
            self.log("stop", reason="run stopped; inspect preceding events and account before resume")
            raise
        finally:
            lock.unlink()
