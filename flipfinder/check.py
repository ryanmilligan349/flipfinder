"""Sanity checks: config loads, regexes compile, Telegram works.

  python -m flipfinder.check            # validate config
  python -m flipfinder.check --telegram # also send a test Telegram message
"""
import argparse
import os

from . import config as cfg
from .notify import Telegram


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--telegram", action="store_true")
    a = p.parse_args()
    s = cfg.load()
    by_cat = {}
    for t in s.targets:
        by_cat.setdefault(t.category, 0)
        by_cat[t.category] += 1
    print(f"{len(s.targets)} targets: " + ", ".join(f"{k} {v}" for k, v in sorted(by_cat.items())))
    runs_per_day = 144
    calls = (s.search_calls_per_run + s.auction_calls_per_run + s.detail_calls_per_run) * runs_per_day
    print(f"worst-case eBay calls/day at 10-min runs: {calls} (free limit 5000)")
    for k in ("EBAY_CLIENT_ID", "EBAY_CLIENT_SECRET", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "ANTHROPIC_API_KEY"):
        print(f"  {k:20} {'set' if os.environ.get(k) else 'missing'}")
    if a.telegram:
        ok = Telegram().send("✅ FlipFinder is connected. Deal alerts will appear here.")
        print("telegram test:", "sent" if ok else "FAILED")


if __name__ == "__main__":
    main()
