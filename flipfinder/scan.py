"""One scan run: search eBay, score listings, send Telegram alerts.

Usage:
  python -m flipfinder.scan                 # live (needs EBAY_CLIENT_ID / EBAY_CLIENT_SECRET)
  python -m flipfinder.scan --dry-run       # don't send alerts or save state, just print
  python -m flipfinder.scan --fixtures tests/fixtures   # offline test with saved eBay responses
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import timedelta
from pathlib import Path

from . import config as cfg
from .ebay import EbayClient, EbayError
from .commands import handle_commands
from .notify import Telegram, format_alert
from .scoring import Listing, enrich_with_detail, evaluate, match_target, now, parse_summary
from .state import State
from .vetting import vet


class FixtureClient:
    """Stands in for EbayClient using saved JSON (for offline testing)."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.calls = 0
        self.items = json.loads((self.folder / "search.json").read_text())["itemSummaries"]
        details = self.folder / "details.json"
        self.details = json.loads(details.read_text()) if details.exists() else {}

    def search(self, query, min_price, max_price, limit=50, category_ids=None, sort="newlyListed",
               buying_options="FIXED_PRICE|AUCTION|BEST_OFFER"):
        self.calls += 1
        allowed = set(buying_options.split("|"))
        return [i for i in self.items if set(i.get("buyingOptions", [])) & allowed]

    def get_item(self, item_id):
        self.calls += 1
        return self.details.get(item_id, {})


def build_schedule(targets):
    """Cyclic schedule: priority 1 appears 4x per cycle, priority 2 twice, priority 3 once."""
    ts = sorted(targets, key=lambda t: (t.priority, t.id))
    sched = []
    for rnd in range(4):
        for t in ts:
            if t.priority <= 1 or (t.priority == 2 and rnd % 2 == 0) or (t.priority >= 3 and rnd == 0):
                sched.append(t)
    return sched


def pick_targets(targets, run_no: int, cursor: int, budget: int):
    """Take the next `budget` distinct targets from the cyclic schedule."""
    sched = build_schedule(targets)
    if not sched:
        return [], cursor
    chosen, ids, i = [], set(), cursor
    while len(chosen) < budget and i < cursor + len(sched):
        t = sched[i % len(sched)]
        i += 1
        if t.id not in ids:
            ids.add(t.id)
            chosen.append(t)
    return chosen, i % len(sched)


def run_share(last_run, at: float, full_minutes: float) -> float:
    """Share of the full per-run call budget to use, from the time since the last run."""
    if not last_run or full_minutes <= 0:
        return 1.0
    return max(0.0, min(1.0, (at - last_run) / 60 / full_minutes))


def run(args) -> int:
    s = cfg.load()
    state = State()
    state.prune(s.seen_ttl_days)
    state.data["run"] = state.data.get("run", 0) + 1
    run_no = state.data["run"]

    if args.fixtures:
        client = FixtureClient(Path(args.fixtures))
    else:
        try:
            client = EbayClient(os.environ.get("EBAY_CLIENT_ID", ""), os.environ.get("EBAY_CLIENT_SECRET", ""),
                                s.marketplace, s.delivery_postcode)
        except EbayError as e:
            print(f"ERROR: {e}")
            return 2

    tg = Telegram()
    if not args.dry_run and not args.fixtures:
        handle_commands(tg, state, s)
    if state.data.get("paused"):
        if not args.dry_run:
            state.save()
        print(f"run {run_no}: paused from Telegram, nothing searched")
        return 0
    ai_cfg = s.ai_vetting or {}
    ai_left = ai_cfg.get("max_per_run", 0) if ai_cfg.get("enabled") else 0
    at = now().timestamp()
    share = run_share(state.data.get("last_run"), at, s.raw.get("full_run_minutes", 0))
    state.data["last_run"] = at
    search_calls, auction_calls, detail_left = (
        max(1, round(n * share)) if n else 0
        for n in (s.search_calls_per_run, s.auction_calls_per_run, s.detail_calls_per_run))
    sent = 0
    report = []

    tied, limit = state.data.get("stock"), (s.raw.get("stock") or {}).get("limit")
    over = tied is not None and limit is not None and tied > limit
    cands = {}  # item id -> (listing, target, alert key, seen key, new auction?, verdict)

    def consider(lst: Listing, t, key: str, seen_key=None, new_auction: bool = False):
        v = evaluate(lst, t, s, new_auction=new_auction, over_stock=over)
        if v.ok and lst.item_id not in cands:
            cands[lst.item_id] = (lst, t, key, seen_key, new_auction, v)

    def later(seen_key):
        """Forget we saw it, so the next run looks again."""
        if seen_key:
            state.data["seen"].pop(seen_key, None)

    def send_best():
        """Best deals first, so a busy run drops the weakest and not whatever came last."""
        nonlocal detail_left, ai_left, sent
        for lst, t, key, seen_key, new_auction, v in sorted(cands.values(), key=lambda c: -c[5].score):
            if sent >= s.raw.get("max_alerts_per_run", 8) or detail_left <= 0:
                report.append(f"  … {t.id}: {lst.title[:60]} – will look again next run")
                later(seen_key)
                continue
            # read the full listing first (returns policy, description)
            detail_left -= 1
            try:
                enrich_with_detail(lst, client.get_item(lst.item_id))
            except EbayError as e:
                print(f"detail failed {lst.item_id}: {e}")
            v = evaluate(lst, t, s, use_description=True, new_auction=new_auction, over_stock=over)
            if not v.ok:
                report.append(f"  ✗ {t.id}: {lst.title[:60]} – {v.reason} (after reading listing)")
                continue
            ai = None
            if ai_left > 0:
                ai_left -= 1
                ai = vet(lst, t, v, ai_cfg.get("model", "claude-haiku-5-5"))
                if ai and ai.get("verdict") == "skip" and ai_cfg.get("drop_on_skip", False):
                    report.append(f"  ✗ {t.id}: {lst.title[:60]} – AI says skip")
                    continue
            msg = format_alert(lst, t, v, ai, new_auction=new_auction, over_stock=over)
            report.append(f"  ✓ ALERT {t.id}: {lst.title[:60]} £{lst.total:.0f} profit £{v.profit:.0f}")
            if not args.dry_run:
                tg.send(msg, url=lst.url, photo=lst.image)
                state.mark_alerted(key, {"id": lst.item_id, "target": t.id, "total": lst.total, "profit": v.profit})
            else:
                print(msg + "\n" + lst.url + "\n")
            sent += 1

    na_cfg = s.raw.get("new_auction_alerts") or {}
    na_on = bool(na_cfg.get("enabled"))
    na_pri = set(na_cfg.get("priorities") or [1])
    na_cats = set(na_cfg.get("categories") or [])

    # ---- pass 1: newly listed (Buy It Now / Best Offer, plus new auctions on top targets)
    chosen, state.data["cursor"] = pick_targets(s.targets, run_no, state.data.get("cursor", 0),
                                                search_calls)
    for t in chosen:
        try:
            items = client.search(t.query, s.min_spend, s.max_spend, limit=50, category_ids=s.cat_ids(t))
        except EbayError as e:
            print(f"search failed for {t.id}: {e}")
            continue
        for raw in items:
            iid = raw.get("itemId")
            if not iid or state.seen(iid):
                continue
            lst = parse_summary(raw)
            # a search can surface other models we track (e.g. OM-1 search shows an OM-2)
            tt = t if t.title_matches(lst.title) else match_target(lst.title, [x for x in s.targets if x.category == t.category])
            if lst.is_auction:
                # newly started auctions on the targets you care most about: alert once so you can
                # watchlist it / make an early offer. The usual ending-soon alert still follows in pass 2.
                key = f"new:{iid}"
                fresh = lst.created is None or now() - lst.created <= timedelta(hours=na_cfg.get("max_age_hours", 24))
                wanted = tt and (tt.category in na_cats if na_cats else tt.priority in na_pri)
                if (wanted and na_on and fresh
                        and not state.seen(key) and not state.alerted(key)):
                    state.mark_seen(key)
                    consider(lst, tt, key, seen_key=key, new_auction=True)
                continue
            if not tt:
                continue  # not ours; leave unseen so the right search can still pick it up
            state.mark_seen(iid)
            consider(lst, tt, f"bin:{iid}", seen_key=iid)

    # ---- pass 2: auctions ending soon (priority-1 targets, rotating)
    p1 = sorted([t for t in s.targets if t.priority <= 1], key=lambda t: t.id)
    if p1 and auction_calls > 0:
        start = state.data.get("auction_cursor", 0) % len(p1)
        auc_targets = (p1[start:] + p1[:start])[:auction_calls]
        state.data["auction_cursor"] = start + auction_calls
        window = timedelta(hours=s.auction_alert_window_hours)
        for t in auc_targets:
            try:
                items = client.search(t.query, 1, s.max_spend, limit=50, sort="endingSoonest",
                                      buying_options="AUCTION", category_ids=s.cat_ids(t))
            except EbayError as e:
                print(f"auction search failed for {t.id}: {e}")
                continue
            for raw in items:
                lst = parse_summary(raw)
                if not lst.end_time or lst.end_time - now() > window or lst.end_time < now():
                    continue
                key = f"auc:{lst.item_id}"
                if state.alerted(key):
                    continue
                tt = t if t.title_matches(lst.title) else match_target(lst.title, [x for x in s.targets if x.category == t.category])
                if tt:
                    consider(lst, tt, key)

    send_best()

    state.bump("runs")
    state.bump("alerts", sent)
    state.bump("api_calls", client.calls)
    if not args.dry_run:
        state.save()

    print(f"run {run_no}: searched {len(chosen)} targets, {client.calls} API calls, {sent} alerts")
    for line in report:
        print(line)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true", help="print alerts instead of sending; don't save state")
    p.add_argument("--fixtures", help="folder with search.json (and details.json) for offline testing")
    args = p.parse_args(argv)
    sys.exit(run(args))


if __name__ == "__main__":
    main()
