"""Daily price-guide refresh.

For each target, pulls up to 200 live UK Buy It Now listings, keeps working
examples that match the target, and records a percentile of their total price
as a market resale estimate. Writes data/price_guide.json.

  python -m flipfinder.refresh_prices            # live
  python -m flipfinder.refresh_prices --only om2n,xa
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
from datetime import datetime, timezone

from . import config as cfg
from .ebay import EbayClient, EbayError
from .scoring import NEGATED, parse_summary


def percentile(values, q):
    vals = sorted(values)
    if not vals:
        return None
    k = (len(vals) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--only", help="comma-separated target ids")
    args = p.parse_args(argv)

    s = cfg.load()
    pg = s.price_guide
    client = EbayClient(os.environ.get("EBAY_CLIENT_ID", ""), os.environ.get("EBAY_CLIENT_SECRET", ""),
                        s.marketplace, s.delivery_postcode)
    path = cfg.DATA_DIR / "price_guide.json"
    guide = json.loads(path.read_text()) if path.exists() else {}
    only = set(args.only.split(",")) if args.only else None

    for t in s.targets:
        if only and t.id not in only:
            continue
        try:
            items = client.search(t.query, 5, max(t.resale * 3, 50), limit=200, sort="price",
                                  buying_options="FIXED_PRICE", category_ids=s.cat_ids(t))
        except EbayError as e:
            print(f"{t.id}: search failed: {e}")
            continue
        totals = []
        for raw in items:
            lst = parse_summary(raw)
            clean = NEGATED.sub(" ", lst.title)
            if not t.title_matches(lst.title):
                continue
            if re.search(s.global_exclude, clean, re.I) or re.search(s.faulty_words, clean, re.I) \
                    or re.search(s.untested_words, clean, re.I) or "parts" in lst.condition.lower():
                continue
            acc = s.raw.get("accessory_words")
            if acc and re.search(acc, lst.title, re.I):
                continue
            rules = (s.raw.get("category_rules") or {}).get(t.category, {})
            if rules.get("exclude_title") and re.search(rules["exclude_title"], clean, re.I):
                continue
            if rules.get("exclude_condition") and re.search(rules["exclude_condition"], lst.condition or "", re.I):
                continue
            if lst.total < t.resale * pg.get("min_vs_manual", 0.35):
                continue  # far too cheap to be the real thing (parts, accessories, mislistings)
            totals.append(lst.total)
        entry = {"samples": len(totals), "updated": datetime.now(timezone.utc).isoformat(timespec="minutes")}
        if len(totals) >= pg["min_samples"]:
            # asking prices run above what things actually sell for, so discount them
            market = percentile(totals, pg["percentile"]) * pg.get("ask_to_sold", 1.0)
            market = min(market, t.resale * pg["max_vs_manual"])
            entry.update(market_resale=round(market, 2), median_ask=round(statistics.median(totals), 2),
                         low_ask=round(min(totals), 2))
        guide[t.id] = entry
        mr = entry.get("market_resale")
        print(f"{t.id:14} n={len(totals):3}  manual £{t.resale:>4.0f}  market "
              + (f"£{mr:>6.2f}" if mr else "   n/a"))

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(guide, indent=1, sort_keys=True))
    print(f"saved {path} ({client.calls} API calls)")


if __name__ == "__main__":
    main()
