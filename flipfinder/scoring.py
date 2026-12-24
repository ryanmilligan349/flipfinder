"""Turn an eBay listing into a deal score."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from .config import Settings, Target

# Phrases that mention a fault word in a *good* way ("no fungus", "haze free")
NEGATED = re.compile(
    r"\b(no|zero|without|free of|free from|not)\s+(visible\s+)?(fungus|haze|scratches|faults?|errors?|issues?|"
    r"stuck pixels|dents)\b|\b(fungus|haze|scratch|fault|error)[- ]free\b",
    re.I,
)


@dataclass
class Listing:
    item_id: str
    title: str
    url: str
    price: float
    shipping: Optional[float]
    buying: list
    bid_count: int = 0
    end_time: Optional[datetime] = None
    image: Optional[str] = None
    seller: str = ""
    feedback_pct: Optional[float] = None
    feedback_score: Optional[int] = None
    condition: str = ""
    created: Optional[datetime] = None
    returns_accepted: Optional[bool] = None
    description: str = ""
    categories: list = field(default_factory=list)  # eBay category names (leaf + parents)

    @property
    def is_auction(self) -> bool:
        return "AUCTION" in self.buying and "FIXED_PRICE" not in self.buying

    @property
    def total(self) -> float:
        return round(self.price + (self.shipping if self.shipping is not None else 4.0), 2)


def _dt(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_summary(it: dict) -> Listing:
    price = it.get("currentBidPrice") or it.get("price") or {}
    ship = None
    for opt in it.get("shippingOptions") or []:
        cost = (opt.get("shippingCost") or {}).get("value")
        if cost is not None:
            v = float(cost)
            ship = v if ship is None else min(ship, v)
    seller = it.get("seller") or {}
    return Listing(
        item_id=it.get("itemId", ""),
        title=it.get("title", ""),
        url=it.get("itemWebUrl", ""),
        price=float(price.get("value", 0) or 0),
        shipping=ship,
        buying=it.get("buyingOptions") or [],
        bid_count=int(it.get("bidCount") or 0),
        end_time=_dt(it.get("itemEndDate")),
        image=(it.get("image") or {}).get("imageUrl"),
        seller=seller.get("username", ""),
        feedback_pct=float(seller["feedbackPercentage"]) if seller.get("feedbackPercentage") else None,
        feedback_score=int(seller["feedbackScore"]) if seller.get("feedbackScore") is not None else None,
        condition=it.get("condition", "") or "",
        created=_dt(it.get("itemCreationDate")),
        categories=[c.get("categoryName", "") for c in (it.get("categories") or []) if c.get("categoryName")],
    )


def enrich_with_detail(lst: Listing, detail: dict) -> None:
    path = detail.get("categoryPath") or ""
    if path:
        lst.categories = list(dict.fromkeys(lst.categories + [p for p in path.split("|") if p]))
    rt = detail.get("returnTerms") or {}
    if "returnsAccepted" in rt:
        lst.returns_accepted = bool(rt["returnsAccepted"])
    text = " ".join(filter(None, [
        detail.get("shortDescription"),
        detail.get("conditionDescription"),
        re.sub(r"<[^>]+>", " ", detail.get("description") or ""),
    ]))
    lst.description = re.sub(r"\s+", " ", text).strip()[:4000]


@dataclass
class Verdict:
    ok: bool
    reason: str = ""
    profit: float = 0.0
    roi: float = 0.0
    resale_net: float = 0.0
    resale: float = 0.0     # resale value used (a lot's is worked out from its title)
    max_bid: Optional[float] = None
    flags: list = field(default_factory=list)
    untested: bool = False
    speed: float = 0.7      # 0.35 (slow seller) to 1.0 (sells about weekly or faster)

    @property
    def score(self) -> float:
        """What decides which deals you hear about first: profit, weighted by how fast it sells."""
        return self.profit * self.speed


def sale_speed(t: Target) -> float:
    pw = t.per_week if t.per_week is not None else (t.sold_30d / 4.3 if t.sold_30d else None)
    return 0.7 if pw is None else max(0.35, min(1.0, pw / 4))


def lot_resale(title: str, s: Settings) -> float:
    """Rough resale of a camera job lot from what its title names: a base, plus a value for
    each brand mentioned (good brands count more), plus a little per camera if a count is given.
    Lots are split and sold one by one, so this is what the named cameras usually fetch untested."""
    cfg = s.raw.get("job_lots") or {}
    low = title.lower()
    value = float(cfg.get("base", 20))
    for brand, worth in (cfg.get("brands") or {}).items():
        if re.search(brand, low):
            value += float(worth)
    m = re.search(r"\b(\d{1,2})\s*(x\s*)?(vintage\s+|film\s+|35mm\s+|slr\s+|old\s+|mixed\s+)*cameras?\b|\bx\s?(\d{1,2})\b|\b(\d{1,2})\s?x\b", low)
    if m:
        n = int(next(g for g in (m.group(1), m.group(4), m.group(5)) if g))
        value += min(n, int(cfg.get("max_counted", 15))) * float(cfg.get("per_camera", 4))
    return min(value, float(cfg.get("cap", 300)))


def evaluate(lst: Listing, t: Target, s: Settings, use_description: bool = False,
             new_auction: bool = False, over_stock: bool = False) -> Verdict:
    v = _evaluate(lst, t, s, use_description, new_auction, over_stock)
    v.speed = sale_speed(t)
    return v


def _evaluate(lst: Listing, t: Target, s: Settings, use_description: bool, new_auction: bool,
              over_stock: bool) -> Verdict:
    text = lst.title + (" " + lst.description if use_description else "")
    clean = NEGATED.sub(" ", text)

    if not t.title_matches(lst.title):
        return Verdict(False, "title doesn't match target")
    if re.search(s.global_exclude, clean, re.I):
        return Verdict(False, "excluded keyword")
    acc = s.raw.get("accessory_words")
    if acc and re.search(acc, lst.title, re.I):
        return Verdict(False, "accessory / not the item")
    bad_cat = s.raw.get("exclude_category")
    if bad_cat:
        ok_names = set(s.raw.get("exclude_category_allow") or [])
        for c in lst.categories:
            if c not in ok_names and re.search(bad_cat, c, re.I):
                return Verdict(False, f"listed in a parts/accessories category ({c})")
    rules = (s.raw.get("category_rules") or {}).get(t.category, {})
    if rules.get("exclude_title") and re.search(rules["exclude_title"], clean, re.I):
        return Verdict(False, f"{t.category} rule: excluded word")
    if rules.get("exclude_title_only") and re.search(rules["exclude_title_only"], lst.title, re.I):
        return Verdict(False, f"{t.category} rule: looks like a part, not the whole item")
    if rules.get("exclude_condition") and re.search(rules["exclude_condition"], lst.condition or "", re.I):
        return Verdict(False, f"{t.category} rule: condition '{lst.condition}'")

    faulty = bool(re.search(s.faulty_words, clean, re.I)) or "parts" in lst.condition.lower()
    if faulty and not t.allow_faulty:
        return Verdict(False, "faulty / for parts")
    untested = bool(re.search(s.untested_words, clean, re.I))
    is_lot = t.category == "lot"

    flags = []
    risk = 0.0
    if untested and not is_lot:  # a lot's value is already an untested value
        if not t.working:        # with sold prices, the untested value is worked out below instead
            risk += s.risk["untested"]
        flags.append("untested")
    if lst.returns_accepted is False:
        risk += s.risk["no_returns"]
        flags.append("no returns")
    if lst.feedback_pct is not None and lst.feedback_pct < s.min_feedback_pct:
        return Verdict(False, f"seller feedback {lst.feedback_pct}%")
    if lst.feedback_score is not None and lst.feedback_score < s.min_feedback_score:
        risk += s.risk["low_feedback"]
        flags.append(f"new seller ({lst.feedback_score} feedback)")
    if t.fake_risk:
        flags.append("check authenticity")

    resale = lot_resale(lst.title, s) if is_lot else t.expected_resale
    full = resale
    max_cost = t.max_cost
    limit_name = "your limit for this model"
    if t.working and untested:
        # some work and sell as tested, the rest go as spares
        p = s.raw.get("untested_works_chance", 0.5)
        resale = p * resale + (1 - p) * min(t.untested_value, resale)
        share = t.working * s.raw.get("untested_max_share", 0.4)
        if max_cost is None or share < max_cost:
            max_cost, limit_name = share, "your ceiling for an untested one"
    falling = t.trend is not None and t.trend <= s.raw.get("falling_trend", -1)
    if falling:
        flags.append(f"price falling ({t.trend:+.0%} in 6 months)")
    post_out = s.outbound_postage.get(t.size, 5.0)
    net = resale * (1 - s.sell_fee_rate) - s.sell_fee_fixed - post_out
    net_risked = net * (1 - risk)
    min_profit = rules.get("min_profit", s.min_profit)
    min_roi = rules.get("min_roi", s.min_roi)
    if untested and not is_lot:
        # untested gear is a gamble you want to hear about: a lower bar, clearly flagged
        min_profit = min(min_profit, s.raw.get("untested_min_profit", min_profit))
        min_roi = min(min_roi, s.raw.get("untested_min_roi", min_roi))

    if falling:
        min_roi = max(min_roi, s.raw.get("falling_min_roi", min_roi))
    if over_stock:
        st = s.raw.get("stock") or {}
        min_profit = max(min_profit, st.get("over_min_profit", min_profit))
        min_roi = max(min_roi, st.get("over_min_roi", min_roi))

    if lst.is_auction:
        afloor = s.raw.get("auction_min_price_ratio", 0)
        # a just-started auction sits at its opening bid (often 99p), so the floor doesn't apply
        if afloor and not is_lot and not new_auction and lst.total < resale * afloor:
            return Verdict(False, f"auction under {afloor:.0%} of £{resale:.0f} – likely a part or accessory")
        # recommend a ceiling: the most you can pay and still hit min profit & ROI
        ship = lst.shipping if lst.shipping is not None else 4.0
        ceiling = min(net_risked - min_profit, net_risked / (1 + min_roi)) - ship
        if max_cost is not None:
            ceiling = min(ceiling, max_cost - ship)
        ceiling = float(math.floor(max(0.0, ceiling)))
        profit = net_risked - lst.total
        ok = lst.total + 0.01 < ceiling + ship and ceiling + ship <= s.max_spend
        return Verdict(ok, "auction below ceiling" if ok else "current bid already too high",
                       profit=round(profit, 2), roi=round(profit / max(lst.total, 1), 2),
                       resale_net=round(net, 2), max_bid=ceiling, flags=flags, untested=untested,
                       resale=round(resale, 2))

    cost = lst.total
    floor = s.raw.get("min_price_ratio", 0)
    low = full * floor
    if t.untested_value:  # a real untested one can sell for well under 30% of a working one
        low = min(low, 0.3 * t.untested_value if untested else 0.4 * t.untested_value)
    if floor and not is_lot and cost < low:
        return Verdict(False, f"suspiciously cheap (under £{low:.0f}) – likely accessory or scam")
    fake_floor = s.raw.get("fake_risk_min_ratio", 0)
    if t.fake_risk and fake_floor and cost < resale * fake_floor:
        return Verdict(False, f"too cheap to be genuine (under {fake_floor:.0%} of £{resale:.0f}) – likely fake")
    if cost > s.max_spend:
        return Verdict(False, "over max spend")
    if cost < s.min_spend:
        return Verdict(False, "under min spend")
    if max_cost is not None and cost > max_cost:
        return Verdict(False, f"over £{max_cost:.0f}, {limit_name}")
    profit = net_risked - cost
    roi = profit / cost if cost else 0
    ok = profit >= min_profit and roi >= min_roi
    return Verdict(ok, "deal" if ok else f"profit £{profit:.0f} / ROI {roi:.0%} too low",
                   profit=round(profit, 2), roi=round(roi, 2), resale_net=round(net, 2),
                   flags=flags, untested=untested, resale=round(resale, 2))


def match_target(title: str, targets: list) -> Optional[Target]:
    """Best-matching target: its regex must match, then most query words in the title wins."""
    low = title.lower()
    best, best_score = None, 0
    for t in targets:
        if not t.title_matches(title):
            continue
        words = [w for w in re.split(r"[\s/]+", t.query.lower()) if len(w) > 1]
        score = sum(1 for w in words if w in low) / max(len(words), 1)
        if score > best_score:
            best, best_score = t, score
    return best if best_score >= 0.5 else None


def now() -> datetime:
    return datetime.now(timezone.utc)
