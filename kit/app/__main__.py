"""Checkout, module and frozen entry point; child dispatch precedes all GUI imports."""
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def child_output():
    # A windowed bootloader can leave stdout unset even with an inherited pipe.
    if getattr(sys, "frozen", False) and sys.platform == "win32" and sys.stdout is None:
        import ctypes
        import msvcrt
        import os
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetStdHandle.argtypes = [ctypes.c_ulong]
        kernel.GetStdHandle.restype = ctypes.c_void_p
        handle = kernel.GetStdHandle(ctypes.c_ulong(-11).value)
        # Task Scheduler can launch a windowed helper without any output handle.
        destination = os.devnull if handle in (None, 0, ctypes.c_void_p(-1).value) else msvcrt.open_osfhandle(handle, os.O_WRONLY)
        sys.stdout = open(destination, "w", encoding="utf-8", errors="replace", buffering=1)
        sys.stderr = sys.stdout


START_FAILED = "The app could not start. Check that Microsoft Edge WebView2 is installed (docs/APP.md), then try again."


def start_failed():
    print(START_FAILED)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, START_FAILED, "Noah Edge", 0x10)
        except Exception:
            pass
    return 1


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("--run-cli", "--worker", "--schedule"):
        child_output()
        if args[0] == "--run-cli":
            from kit.live.run import main as run
            return run(args[1:])
        if args[0] == "--schedule":
            from kit.app.schedule import main as schedule
            return schedule(args[1:])
        from kit.app.worker import main as worker
        return worker(args[1:])
    if args == ["--window"] or (not args and getattr(sys, "frozen", False)):
        try:
            from kit.app.desktop import main as desktop
            return desktop()
        except Exception:
            return start_failed()
    if args:
        raise SystemExit("Usage: kit.app [--window]")
    from kit.app.server import main as browser
    return browser()


if __name__ == "__main__":
    sys.exit(main())
