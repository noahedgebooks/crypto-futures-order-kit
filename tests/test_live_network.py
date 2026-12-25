"""Section 13.4 opt-in public contracts. No private calls, max 20 requests per venue."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--network", action="store_true")
    args = ap.parse_args(argv)
    if not args.network:
        print("test_live_network SKIP (requires --network; section 13.4)")
        return
    from kit.live.config import Settings, VENUES
    from kit.live.run import adapter
    for name in VENUES:
        v = adapter(Settings(venue=name))
        original = v.http.request
        count = [0]
        def bounded(*a, **k):
            count[0] += 1
            if count[0] > 20:
                raise ValueError("public contract request cap")
            return original(*a, **k)
        v.http.request = bounded
        info = v.instruments()
        btc = "BTC-USDT-SWAP" if name == "okx_swap" else "BTCUSDT"
        assert info and info[btc].managed and info[btc].opening
        assert info[btc].contract > 0 and info[btc].step > 0
        assert info[btc].minimum >= 0 and info[btc].maximum >= info[btc].minimum
        kept = sum(i.managed for i in info.values())
        assert 0 < kept <= len(info)
        print("test_live_network PASS %s (%d public requests; %d total, %d supported)" % (name, count[0], len(info), kept))


if __name__ == "__main__":
    main()
