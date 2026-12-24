"""Sold prices, stock limit, ranking and Telegram commands (added 21 Dec 2026)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT))

from flipfinder import config as cfg  # noqa: E402
from flipfinder.commands import handle_commands, reply_to  # noqa: E402
from flipfinder.scoring import evaluate  # noqa: E402
from test_scoring import item  # noqa: E402


class SoldPrices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = cfg.load()
        cls.t = {t.id: t for t in cls.s.targets}

    def test_every_sold_price_has_a_target(self):
        import yaml
        ids = set(yaml.safe_load((ROOT / "config/sold_prices.yaml").read_text())["prices"])
        self.assertEqual(ids - set(self.t), set())

    def test_xa2_uses_sold_price(self):
        self.assertEqual(self.t["xa2"].expected_resale, 63)       # lower of 74 x 0.92 and the £63 average

    def test_real_buys(self):
        # the £15.92 spares Canonet is the kind of buy the old 30% floor threw away
        v = evaluate(item("Canon Canonet QL17 GIII spares or repair", 12.53, 3.39), self.t["canonetgiii"], self.s)
        self.assertTrue(v.ok, v.reason)
        # £47 for an unlabelled XA2 only made £13
        self.assertFalse(evaluate(item("Olympus XA2 camera", 47, 0), self.t["xa2"], self.s).ok)

    def test_untested_ceiling(self):
        v = evaluate(item("Olympus XA2 untested", 32, 0), self.t["xa2"], self.s)
        self.assertFalse(v.ok)
        self.assertIn("ceiling", v.reason)

    def test_auction_max_bid_respects_untested_ceiling(self):
        a = item("Olympus OM-1 untested", 10, 4, buyingOptions=["AUCTION"], currentBidPrice={"value": "10"})
        v = evaluate(a, self.t["om1"], self.s)
        self.assertLessEqual(v.max_bid + 4, self.t["om1"].working * 0.4)

    def test_stock_limit_raises_the_bar(self):
        lst = item("Olympus XA2 tested working", 32, 0)
        self.assertTrue(evaluate(lst, self.t["xa2"], self.s).ok)
        self.assertFalse(evaluate(lst, self.t["xa2"], self.s, over_stock=True).ok)

    def test_stale_prices_are_ignored(self):
        t = cfg.Target(id="xa2", name="x", category="film", query="x", resale=42)
        cfg.apply_sold_prices([t], self.s.raw, ROOT / "config/sold_prices.yaml", today=date(2027, 6, 1))
        self.assertIsNone(t.working)
        self.assertEqual(t.resale, 42)

    def test_one_touch(self):
        t = self.t["nikononetouch"]
        for title, want in [("Nikon One Touch 35mm film camera", True), ("Nikon L35AF2 compact", True),
                            ("Nikon L35 AF3 camera", True), ("Nikon One Touch Zoom 90", False),
                            ("Nikon L35AF Pikaichi", False), ("Nikon One Touch 100 35mm", False),
                            ("Nikon One Touch AF 35mm Film Camera Empty Plastic Carry Case", False),
                            ("Vintage Nikon The One Touch System Camera Presentation Case", False),
                            ("Nikon One Touch 35mm camera with case", True)]:
            self.assertEqual(t.title_matches(title), want, title)
        self.assertFalse(self.t["l35af"].title_matches("Nikon L35AF2 One Touch"))
        self.assertTrue(self.t["l35af"].title_matches("Nikon L35AF camera"))
        for words in ("untested", "tested working"):
            title = f"Nikon One Touch 35mm camera {words}"
            for price, want in [(15, True), (36, True), (37, False)]:
                v = evaluate(item(title, price, 4), t, self.s)
                self.assertEqual(v.ok, want, (title, price, v.reason))
            a = item(title, 10, 4, buyingOptions=["AUCTION"], currentBidPrice={"value": "10"})
            self.assertLessEqual(evaluate(a, t, self.s).max_bid + 4, 40)

    def test_call_budget(self):
        from flipfinder.scan import run_share
        self.assertEqual(run_share(None, 0, 40), 1.0)
        self.assertEqual(run_share(1000, 1000 + 3600, 40), 1.0)
        self.assertEqual(run_share(1000, 1000 + 600, 40), 0.25)
        s = self.s
        full = s.search_calls_per_run + s.auction_calls_per_run + s.detail_calls_per_run
        self.assertLess(full * 24 * 60 / s.full_run_minutes, 4000)
        self.assertGreaterEqual(s.auction_calls_per_run, sum(t.priority <= 1 for t in s.targets))

    def test_new_titles(self):
        for tid, title, want in [
            ("nikonfe", "Nikon FE 35mm SLR with 50mm", True), ("nikonfe", "Nikon FE2 body", False),
            ("nikonfm", "Nikon FM2n body", False), ("mju3", "Olympus mju III 80 zoom", True),
            ("mju2", "Olympus mju III 80", False), ("g9", "Canon PowerShot G9 X Mark II", False),
            ("g9", "Canon PowerShot G9 12.1MP", True), ("af600", "Nikon AF600 QD", True),
            ("canonetql19", "Canon Canonet QL19", True), ("penft", "Olympus Pen-FT half frame", True),
            ("ccdcompact", "Canon IXUS 80 IS", False), ("ixus80", "Canon IXUS 80 IS", True),
        ]:
            self.assertEqual(self.t[tid].title_matches(title), want, (tid, title))


class Ranking(unittest.TestCase):
    def test_best_first_and_the_rest_retry(self):
        fix, data = Path(tempfile.mkdtemp()), tempfile.mkdtemp()
        try:
            items = [{"itemId": f"v1|{i}|0", "title": "Olympus OM-1 35mm SLR tested working", "itemWebUrl": "https://e/x",
                      "buyingOptions": ["FIXED_PRICE"], "price": {"value": str(p)},
                      "shippingOptions": [{"shippingCost": {"value": "0"}}],
                      "seller": {"username": "s", "feedbackPercentage": "100", "feedbackScore": 300}}
                     for i, p in enumerate([60, 58, 56, 54, 52, 50, 48, 46, 44, 42])]
            (fix / "search.json").write_text(json.dumps({"itemSummaries": items}))
            env = {**os.environ, "FLIPFINDER_DATA": data}
            for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
                env.pop(k, None)
            run = lambda: subprocess.run([sys.executable, "-m", "flipfinder.scan", "--fixtures", str(fix)],
                                         cwd=ROOT, env=env, capture_output=True, text=True)
            one = run()
            self.assertEqual(one.returncode, 0, one.stderr)
            first = json.loads((Path(data) / "state.json").read_text())["alerted"]
            self.assertIn("bin:v1|9|0", first)          # the cheapest, listed last
            self.assertNotIn("bin:v1|0|0", first)
            path = Path(data) / "state.json"
            state = json.loads(path.read_text())
            state["last_run"] -= 3600                    # the next scan comes an hour later
            path.write_text(json.dumps(state))
            run()
            both = json.loads((Path(data) / "state.json").read_text())["alerted"]
            self.assertEqual(len(both), 10)             # nothing lost
        finally:
            shutil.rmtree(fix, ignore_errors=True)
            shutil.rmtree(data, ignore_errors=True)


class Commands(unittest.TestCase):
    def test_stock_maths(self):
        st = SimpleNamespace(data={})
        self.assertIn("over your £150", reply_to("/stock 334", st, 150))
        reply_to("/stock -200.50", st, 150)
        reply_to("/stock +22", st, 150)
        self.assertEqual(st.data["stock"], 155.5)
        self.assertIn("paused", reply_to("/pause", st, 150))
        self.assertIsNone(reply_to("hello", st, 150))

    def test_only_the_owner(self):
        st, sent = SimpleNamespace(data={}), []
        tg = SimpleNamespace(chat_id="1", send=sent.append, updates=lambda o: [
            {"update_id": 5, "message": {"chat": {"id": 2}, "text": "/pause"}},
            {"update_id": 6, "message": {"chat": {"id": 1}, "text": "/stock 90"}}])
        handle_commands(tg, st, SimpleNamespace(raw={"stock": {"limit": 150}}))
        self.assertNotIn("paused", st.data)
        self.assertEqual((st.data["stock"], st.data["tg_offset"], len(sent)), (90, 7, 1))


if __name__ == "__main__":
    unittest.main()
