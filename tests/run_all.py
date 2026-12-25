"""Run every offline test (no network). Usage: python tests/run_all.py"""
import os
import sys
import time
import traceback
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def tree_entries(root):
    return {str(Path(folder, name).relative_to(root))
            for folder, dirs, files in os.walk(root) for name in dirs + files}


def check_tree(root, before):
    added = sorted(tree_entries(root) - before)
    assert not added, "New kit files or folders left by tests: " + ", ".join(added)


BEFORE = tree_entries(ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_live_suite  # noqa: E402
import test_live_basis  # noqa: E402
import test_referral_gate  # noqa: E402
import test_live_bitget_uta  # noqa: E402
import privacy_scan  # noqa: E402
import test_app  # noqa: E402
import test_desktop  # noqa: E402

def main():
    failed = []
    for m in (test_live_suite, test_live_basis, test_referral_gate, test_live_bitget_uta, test_app, test_desktop):
        t = time.time()
        try:
            m.main()
        except Exception:
            traceback.print_exc(file=sys.stdout)
            failed.append(m.__name__)
        print("  (%s %.1fs)" % (m.__name__, time.time() - t), flush=True)
    try:
        privacy_scan.selftest()
        artifacts = privacy_scan.release_artifacts(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        assert not artifacts, artifacts
        print("privacy_scan release artifacts PASS")
    except Exception:
        traceback.print_exc(file=sys.stdout)
        failed.append("privacy_scan_selftest")
    try:
        check_tree(ROOT, BEFORE)
        print("kit folder hygiene PASS (no new files or folders)")
    except Exception:
        traceback.print_exc(file=sys.stdout)
        failed.append("kit_folder_hygiene")
    print("FAILED: " + ", ".join(failed) if failed else "ALL OFFLINE TESTS PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    # Isolate synthetic homes, locks and nested temporary files in system temp; remove all on exit.
    with tempfile.TemporaryDirectory() as temp:
        with patch.object(Path, "home", return_value=Path(temp) / "home"), patch.object(tempfile, "tempdir", temp):
            sys.exit(main())
