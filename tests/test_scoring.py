"""Run with:  python -m unittest discover -s tests"""
import json
import re
from datetime import datetime, timedelta, timezone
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
from flipfinder.scoring import evaluate, lot_resale, match_target, parse_summary  # noqa: E402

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
            n = int(re.search(r"(\d+) alerts", out.stdout).group(1))
            self.assertGreaterEqual(n, 1)
            state = json.loads((Path(tmp) / "state.json").read_text())
            self.assertEqual(len(state["alerted"]), n)
            # second run must not repeat alerts (it may alert on targets the rotation hadn't reached yet)
            first = set(state["alerted"])
            out2 = subprocess.run([sys.executable, "-m", "flipfinder.scan", "--fixtures", str(FIX)],
                                  cwd=ROOT, env=env, capture_output=True, text=True)
            n2 = int(re.search(r"(\d+) alerts", out2.stdout).group(1))
            state2 = json.loads((Path(tmp) / "state.json").read_text())
            self.assertTrue(first <= set(state2["alerted"]))
            self.assertEqual(len(state2["alerted"]), n + n2)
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
            ("kitchenaid", "KitchenAid Artisan Stand Mixer 4.8L Empire Red with bowl and beater", 80),
            ("ipodclassic", "Apple iPod Classic 7th Gen 160GB Silver", 35),
            ("ixus70", "Canon Digital IXUS 70 7.1MP Compact Digital Camera", 12),
            ("sm7b", "Shure SM7B Dynamic Vocal Microphone", 60),
        ]
        for tid, title, price in good:
            self.assertTrue(self.t[tid].title_matches(title), f"no match: {title}")
            v = evaluate(item(title, price), self.t[tid], self.s)
            # must get past every filter (a "profit too low" verdict is just pricing)
            self.assertTrue(v.ok or v.reason.startswith("profit"), f"{title}: {v.reason}")


class NewAuctionAlerts(unittest.TestCase):
    """A freshly started auction on a priority-1 target alerts once, with an early-offer suggestion."""

    def test_new_auction_alerts_once(self):
        fix = Path(tempfile.mkdtemp())
        data = tempfile.mkdtemp()
        try:
            now = datetime.now(timezone.utc)
            iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S.000Z")
            items = [
                {"itemId": "v1|9001|0", "title": "Olympus OM-2N 35mm SLR with Zuiko 50mm f1.8",
                 "itemWebUrl": "https://www.ebay.co.uk/itm/9001", "buyingOptions": ["AUCTION"],
                 "currentBidPrice": {"value": "9.99"}, "price": {"value": "9.99"}, "bidCount": 0,
                 "shippingOptions": [{"shippingCost": {"value": "4.00"}}],
                 "itemCreationDate": iso(now - timedelta(hours=2)), "itemEndDate": iso(now + timedelta(days=6)),
                 "seller": {"username": "s", "feedbackPercentage": "100", "feedbackScore": 300}},
                {"itemId": "v1|9002|0", "title": "Olympus OM-2N 35mm SLR + 50mm (old listing)",
                 "itemWebUrl": "https://www.ebay.co.uk/itm/9002", "buyingOptions": ["AUCTION"],
                 "currentBidPrice": {"value": "9.99"}, "price": {"value": "9.99"}, "bidCount": 0,
                 "shippingOptions": [{"shippingCost": {"value": "4.00"}}],
                 "itemCreationDate": iso(now - timedelta(days=3)), "itemEndDate": iso(now + timedelta(days=4)),
                 "seller": {"username": "s", "feedbackPercentage": "100", "feedbackScore": 300}},
            ]
            (fix / "search.json").write_text(json.dumps({"itemSummaries": items}))
            env = {**os.environ, "FLIPFINDER_DATA": data}
            run = lambda: subprocess.run([sys.executable, "-m", "flipfinder.scan", "--fixtures", str(fix)],
                                         cwd=ROOT, env=env, capture_output=True, text=True)
            out = run()
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("NEW AUCTION", out.stdout)
            self.assertIn("Early offer", out.stdout)
            self.assertIn("1 alerts", out.stdout)        # the 3-day-old auction is skipped
            self.assertIn("0 alerts", run().stdout)      # and no repeat next run
        finally:
            shutil.rmtree(fix, ignore_errors=True)
            shutil.rmtree(data, ignore_errors=True)


class Dec13Scope(unittest.TestCase):
    """Consoles switched off; large handmade chess boards added."""

    def test_consoles_disabled(self):
        self.assertFalse([t for t in cfg.load().targets if t.category == "console"])

    def test_chess_board_matching(self):
        t = {x.id: x for x in cfg.load().targets}["chessboard"]
        self.assertTrue(t.title_matches("Large Handmade Walnut & Maple Inlaid Chess Board 20 inch"))
        self.assertTrue(t.title_matches("Hand made wooden chess board large 50cm with drawer"))
        for bad in ("Large handmade chess pieces only", "Magnetic travel chess set handmade",
                    "Handmade chess board 12 inch", "Vintage large chess board"):
            self.assertFalse(t.title_matches(bad), bad)


class JobLots(unittest.TestCase):
    """Camera job lots (added 14 Dec 2026), e.g. the St Luke's lot in Camera Mixed Lots."""

    @classmethod
    def setUpClass(cls):
        cls.s = cfg.load()
        cls.t = {t.id: t for t in cls.s.targets}

    def test_lot_targets_search_mixed_lots_category(self):
        self.assertEqual(self.s.cat_ids(self.t["lotmixed"]), "45089")

    def test_st_lukes_lot_alerts_with_a_sensible_max_bid(self):
        title = "Job Lot Vintage Film Cameras Canon EOS 300 Olympus Zenit Kowa Lenses Untested"
        lst = item(title, 30, buyingOptions=["AUCTION"], currentBidPrice={"value": "30"})
        v = evaluate(lst, self.t["lotmixed"], self.s)
        self.assertTrue(v.ok, v.reason)
        self.assertTrue(50 <= v.max_bid <= 90, v.max_bid)

    def test_more_named_brands_are_worth_more(self):
        self.assertGreater(lot_resale("Job Lot 9 cameras Canon Nikon Olympus Pentax", self.s),
                           lot_resale("job lot cameras Canon", self.s))

    def test_not_whole_camera_lots_rejected(self):
        for title in ("Canon lenses only job lot", "Kodak Instamatic job lot x6"):
            t = self.t["lotmixed"]
            self.assertFalse(t.title_matches(title) and evaluate(item(title, 20), t, self.s).ok, title)


class Digicams(unittest.TestCase):
    """Y2K digicam targets (added 15 Dec 2026)."""

    def test_digicam_titles(self):
        t = {x.id: x for x in cfg.load().targets}
        for tid, title, want in [
            ("f31fd", "Fujifilm FinePix F31fd 6.3MP Digital Camera", True),
            ("cybershot", "Sony Cyber-shot DSC-W80 7.2MP", True),
            ("cybershot", "Sony Cyber-shot DSC-RX100", False),
            ("mjudigital", "Olympus mju II 35mm film camera", False),
            ("epl3", "Olympus PEN E-PL3 + 14-42mm kit", True),
        ]:
            self.assertEqual(t[tid].title_matches(title), want, title)


class UntestedAndNewAuctions(unittest.TestCase):
    """15 Dec 2026: untested items alert on a lower bar; fresh auctions at 99p aren't floored."""

    @classmethod
    def setUpClass(cls):
        cls.s = cfg.load()
        cls.t = {t.id: t for t in cls.s.targets}

    def test_untested_cheap_compact_alerts(self):
        v = evaluate(item("Minolta Hi-Matic 7sII rangefinder untested", 30), self.t["himatic7sii"], self.s)
        self.assertTrue(v.ok, v.reason)
        self.assertIn("untested", v.flags)

    def test_fresh_auction_at_99p_not_floored(self):
        auc = dict(buyingOptions=["AUCTION"], currentBidPrice={"value": "0.99"})
        lst = item("Minolta Hi-Matic 7sII rangefinder untested", 0.99, **auc)
        self.assertTrue(evaluate(lst, self.t["himatic7sii"], self.s, new_auction=True).ok)
        self.assertFalse(evaluate(lst, self.t["himatic7sii"], self.s).ok)

    def test_compact_titles(self):
        for tid, title, want in [
            ("himatic7sii", "Minolta HI-MATIC 7S II 35mm Film Rangefinder", True),
            ("himatic", "Minolta Hi-Matic 7sII rangefinder", False),
            ("canonetgiii", "Canon Canonet QL17 GIII rangefinder", True),
            ("canonetql17", "Canon Canonet QL17 GIII rangefinder", False),
            ("yashicat3", "Yashica T3 Super Film Camera Carl Zeiss Tessar", True),
        ]:
            self.assertEqual(self.t[tid].title_matches(title), want, title)
