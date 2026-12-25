"""User-scheduled runs using saved keys; never writes or renews confirmation files."""
import argparse
import hashlib
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from kit.app.server import App, SLOTS_FOR, spawn_run
from kit.live import config


def reviewed(cfg, ini):
    """The app writes line 1 = the confirmation line and line 2 = the digest of the settings the user reviewed."""
    try:
        lines = (Path(cfg.state_dir) / "LIVE_CONFIRM.txt").read_text(encoding="utf-8").splitlines()
        digest = hashlib.sha256(ini.read_bytes()).hexdigest()
    except OSError:
        return False
    return lines[:2] == [cfg.confirmation(), "settings_sha256=" + digest]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--mode", choices=("paper", "demo", "dry", "live"), default="paper")
    args = parser.parse_args(argv)
    try:
        ini = Path(args.config).resolve()
        cfg = config.load(ini)
        if cfg.environment != ("demo" if args.mode == "demo" else "production"):
            raise ValueError()
        if args.mode in ("live", "demo") and not reviewed(cfg, ini):
            print("Settings changed since the last reviewed Live/Demo run; open Run in the app and confirm again.")
            return 1
        app = App()
        app.venue = cfg.venue
        env, private = app.environment(SLOTS_FOR[args.mode])
        if cfg.strategy == "basis" and cfg.venue != "binance_um":
            print("Basis: not available yet on this exchange.")
            return 1
        app.collect(spawn_run(ini, args.mode, env, strategy="basis") if cfg.strategy == "basis"
                    else spawn_run(ini, args.mode, env), private)
        print(app.output, end="")
        return app.result["code"]
    except Exception:
        print("Scheduled run refused; check settings, saved keys, permissions and the matching live/demo confirmation.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
