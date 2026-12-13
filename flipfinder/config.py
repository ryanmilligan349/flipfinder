"""Load settings, targets and the price guide."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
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
    # filled from the price guide
    market_resale: Optional[float] = None
    market_samples: int = 0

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
        """Resale value used for scoring: the lower of manual and market figures."""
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

    off = set(raw.get("disabled_categories") or [])
    if off:
        targets = [t for t in targets if t.category not in off]
    min_sold = raw.get("min_sold_30d")
    if min_sold:
        targets = [t for t in targets if t.sold_30d is None or t.sold_30d >= min_sold]
    s = Settings(raw=raw, targets=targets)
    return s
