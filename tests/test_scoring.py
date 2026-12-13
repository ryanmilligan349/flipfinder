"""Run with:  python -m unittest discover -s tests"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flipfinder import config as cfg  # noqa: E402
from flipfinder.scoring import evaluate, match_target, parse_summary  # noqa: E402

FIX = ROOT / "tests" / "fixtures"


def item(title, price, ship=3.5, **kw):
    d = {"itemId": "v1|1|0", "title": title, "price": {"value": str(price)}, "buyingOptions": ["FIXED_PRICE"],
         "shippingOptions": [{"shippingCost": {"value": str(ship)}}],
         "seller": {"username": "x", "feedbackPercentage": "99.5", "feedbackScore": 200}}
    d.update(kw)
    return parse_summary(d)


class ScoringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = cfg.load()
        cls.t = {t.id: t for t in cls.s.targets}

    def test_good_deal(self):
        v = evaluate(item("Olympus OM-2N + 50mm f1.8 working", 50), self.t["om2n"], self.s)
        self.assertTrue(v.ok, v.reason)

    def test_negated_fault_words_are_fine(self):
        v = evaluate(item("Olympus OM-2N + Zuiko 50mm no fungus no haze", 50), self.t["om2n"], self.s)
        self.assertTrue(v.ok, v.reason)

    def test_faulty_rejected(self):
        v = evaluate(item("Olympus OM-2N body faulty shutter", 20), self.t["om2n"], self.s)
        self.assertFalse(v.ok)

    def test_untested_is_discounted(self):
        good = evaluate(item("Olympus Trip 35", 14, 3), self.t["trip35"], self.s)
        unt = evaluate(item("Olympus Trip 35 untested", 14, 3), self.t["trip35"], self.s)
        self.assertGreater(good.profit, unt.profit)
        self.assertIn("untested", unt.flags)

    def test_wrong_variant_excluded(self):
        self.assertFalse(self.t["om2n"].title_matches("Olympus OM-2 Spot Program 50mm"))
        self.assertFalse(self.t["xa"].title_matches("Olympus XA2 compact"))

    def test_overpriced(self):
        v = evaluate(item("Fujifilm XF 35mm f2 R WR", 290, 0), self.t["xf35f2"], self.s)
        self.assertFalse(v.ok)

    def test_best_target_wins(self):
        clothing = [t for t in self.s.targets if t.category == "clothing"]
        t = match_target("The North Face 1996 Retro Nuptse Jacket", clothing)
        self.assertEqual(t.id, "nuptse")

    def test_auction_ceiling(self):
        lst = item("Olympus XA rangefinder", 30, buyingOptions=["AUCTION"], currentBidPrice={"value": "30"})
        v = evaluate(lst, self.t["xa"], self.s)
        self.assertTrue(v.ok)
        self.assertGreater(v.max_bid, 30)


    def test_part_titles_rejected(self):
        for tid, title, price in [
            ("l35af", "Nikon L35 AF2 - auxiliary wide and telephoto lens set in hard case", 37),
            ("bluesjr", "Fender Blues Junior speaker grill cloth original", 7),
            ("om2n", "Olympus OM-2N motor drive only", 30),
        ]:
            v = evaluate(item(title, price), self.t[tid], self.s)
            self.assertFalse(v.ok, title)

    def test_bundles_with_extras_still_pass_the_part_filter(self):
        v = evaluate(item("Olympus OM-2N camera 50mm with T20 flash and motor drive", 45), self.t["om2n"], self.s)
        self.assertNotIn("accessory", v.reason)

    def test_parts_category_rejected(self):
        it = item("Fender Blues Junior", 10, categories=[{"categoryId": "1", "categoryName": "Guitar Amplifier Parts"}])
        v = evaluate(it, self.t["bluesjr"], self.s)
        self.assertFalse(v.ok)
        self.assertIn("category", v.reason)

    def test_clothing_top_category_allowed(self):
        it = item("Arc'teryx Beta AR jacket mens L", 20, categories=[{"categoryName": "Clothes, Shoes & Accessories"}])
        v = evaluate(it, self.t["arcteryx"], self.s)
        self.assertNotIn("category", v.reason)


class ScanDryRun(unittest.TestCase):
    def test_fixture_scan(self):
        tmp = tempfile.mkdtemp()
        try:
            env = {**os.environ, "FLIPFINDER_DATA": tmp}
            out = subprocess.run([sys.executable, "-m", "flipfinder.scan", "--fixtures", str(FIX)],
                                 cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("5 alerts", out.stdout)
            state = json.loads((Path(tmp) / "state.json").read_text())
            self.assertEqual(len(state["alerted"]), 5)
            # second run must not repeat alerts
            out2 = subprocess.run([sys.executable, "-m", "flipfinder.scan", "--fixtures", str(FIX)],
                                  cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertIn("0 alerts", out2.stdout)
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()


class RealAlertRegressions(unittest.TestCase):
    """Titles that were wrongly alerted on 13 Dec 2026 (parts / wrong item), plus real ones that must still pass."""

    @classmethod
    def setUpClass(cls):
        cls.s = cfg.load()
        cls.t = {t.id: t for t in cls.s.targets}

    def auction(self, title, price):
        return item(title, price, buyingOptions=["AUCTION"], currentBidPrice={"value": str(price)})

    def test_parts_and_wrong_items_rejected(self):
        bad = [
            ("kitchenaid", "POURING SHIELD FOR KITCHENAID 4.5-5 QUART TILT HEAD STAND MIXER", 24),
            ("kitchenaid", "KitchenAid Artisan Replacment Trim Band For Classic American Mixer", 20),
            ("kitchenaid", "Kitchen Aid Artisan Speen Control Plate Replacment Part.", 18),
            ("kitchenaid", "KitchenAid Artisan Replacment Front Accessory Port End Cap Mixer", 23),
            ("squiercv", "Squier Classic Vibe Telecaster Tele Neck 2023 Beautiful", 87),
            ("ipodclassic", "160gb Toshiba HDD from iPod Classic 7th Gen *Genuine*", 37),
            ("ccdcompact", "Canon IXUS L-1, a compact Advanced Photo System (APS) film camera", 14),
            ("switcholed", "Nintendo Switch OLED Console Tablet Only White", 80),
            ("sm7b", "SM7B Studio Microphone Black Professional Recording Podcast", 76),
        ]
        for tid, title, price in bad:
            for lst in (item(title, price), self.auction(title, price)):
                ok = self.t[tid].title_matches(title) and evaluate(lst, self.t[tid], self.s).ok
                self.assertFalse(ok, title)

    def test_real_items_still_pass(self):
        good = [
            ("squiercv", "Squier Classic Vibe 50s Telecaster Butterscotch Blonde Maple Neck", 150),
            ("squiercv", "Squier Classic Vibe Stratocaster electric guitar", 150),
            ("switcholed", "Nintendo Switch OLED Console White - Tested - Fully Working", 80),
            ("kitchenaid", "KitchenAid Artisan Stand Mixer 4.8L Empire Red with bowl and beater", 80),
            ("ipodclassic", "Apple iPod Classic 7th Gen 160GB Silver", 35),
            ("ccdcompact", "Canon Digital IXUS 70 7.1MP Compact Digital Camera", 12),
            ("sm7b", "Shure SM7B Dynamic Vocal Microphone", 60),
        ]
        for tid, title, price in good:
            self.assertTrue(self.t[tid].title_matches(title), f"no match: {title}")
            v = evaluate(item(title, price), self.t[tid], self.s)
            # must get past every filter (a "profit too low" verdict is just pricing)
            self.assertTrue(v.ok or v.reason.startswith("profit"), f"{title}: {v.reason}")
