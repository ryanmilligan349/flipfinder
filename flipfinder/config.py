"""Load settings, targets and the price guide."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = Path(os.environ.get("FLIPFINDER_DATA", ROOT / "data"))


@dataclass
class Target:
    id: str
    name: str
    category: str
    query: str
    resale: float
    must: Optional[str] = None
    exclude: Optional[str] = None
    size: str = "small"
    priority: int = 2
    fake_risk: bool = False
    allow_faulty: bool = False
    category_ids: Optional[str] = None   # eBay category id(s); overrides settings.category_ids
    sold_30d: Optional[float] = None     # approx. UK sales per month (from sold listings)
    max_cost: Optional[float] = None     # never alert above this (price + postage), whatever the profit
    # filled from the price guide
    market_resale: Optional[float] = None
    market_samples: int = 0
    # filled from sold_prices.yaml (UK sold listings), while fresh. untested_value can also be set in targets.yaml
    working: Optional[float] = None
    untested_value: Optional[float] = None
    trend: Optional[float] = None
    per_week: Optional[float] = None

    def __post_init__(self):
        self._must = re.compile(self.must, re.I) if self.must else None
        self._exclude = re.compile(self.exclude, re.I) if self.exclude else None

    def title_matches(self, title: str) -> bool:
        if self._must and not self._must.search(title):
            return False
        if self._exclude and self._exclude.search(title):
            return False
        return True

    @property
    def expected_resale(self) -> float:
        """Resale value used for scoring: real sold prices if we have fresh ones,
        otherwise the lower of the manual figure and live asking prices."""
        if self.working:
            return self.resale
        if self.market_resale:
            return min(self.resale, self.market_resale)
        return self.resale


@dataclass
class Settings:
    raw: dict
    targets: list = field(default_factory=list)

    def cat_ids(self, t) -> Optional[str]:
        """eBay category ids to restrict a target's searches to (None = all categories)."""
        if t.category_ids:
            return str(t.category_ids)
        v = (self.raw.get("category_ids") or {}).get(t.category)
        return str(v) if v else None

    def __getattr__(self, item):
        try:
            return self.raw[item]
        except KeyError as e:
            raise AttributeError(item) from e


def apply_sold_prices(targets: list, raw: dict, path: Path, today: Optional[date] = None) -> None:
    """Swap in real sold prices: the lower of what you typically get for a working one
    and the 6-month average of all non-parts sales."""
    if not path.exists():
        return
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    checked = data.get("checked")
    if not isinstance(checked, date) or ((today or date.today()) - checked).days > raw.get("sold_price_max_age_days", 120):
        print("sold_prices.yaml is out of date: using targets.yaml and live asking prices")
        return
    prices = data.get("prices") or {}
    for t in targets:
        p = prices.get(t.id)
        if not p or not p.get("working"):
            continue
        t.working = float(p["working"])
        t.resale = round(min(t.working * raw.get("sale_vs_median", 1.0), p.get("avg6m") or t.working), 2)
        t.untested_value = float(p.get("untested") or t.working * 0.25)
        t.trend = p.get("trend")
        t.per_week = p.get("per_week")


def load(config_dir: Path = CONFIG_DIR) -> Settings:
    with open(config_dir / "settings.yaml", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    with open(config_dir / "targets.yaml", encoding="utf-8") as f:
        tdata = yaml.safe_load(f) or {}
    targets = [Target(**t) for t in tdata.get("targets", [])]

    ids = [t.id for t in targets]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"Duplicate target ids: {sorted(dupes)}")

    guide_path = DATA_DIR / "price_guide.json"
    if guide_path.exists():
        guide = json.loads(guide_path.read_text(encoding="utf-8"))
        for t in targets:
            g = guide.get(t.id)
            if g and g.get("market_resale"):
                t.market_resale = float(g["market_resale"])
                t.market_samples = int(g.get("samples", 0))

    apply_sold_prices(targets, raw, config_dir / "sold_prices.yaml")
    low = set(raw.get("low_priority_categories") or [])
    for t in targets:
        if t.category in low:
            t.priority = 3

    off = set(raw.get("disabled_categories") or [])
    if off:
        targets = [t for t in targets if t.category not in off]
    min_sold = raw.get("min_sold_30d")
    if min_sold:
        targets = [t for t in targets if t.sold_30d is None or t.sold_30d >= min_sold]
    s = Settings(raw=raw, targets=targets)
    return s
