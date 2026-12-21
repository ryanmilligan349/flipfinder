"""Telegram alerts."""
from __future__ import annotations

import html
import os
from datetime import datetime, timezone
from typing import Optional

import time

import requests

from .scoring import Listing, Verdict
from .config import Target


def _fmt_ends(end: Optional[datetime]) -> str:
    if not end:
        return ""
    mins = int((end - datetime.now(timezone.utc)).total_seconds() // 60)
    if mins < 0:
        return "ended"
    h, m = divmod(mins, 60)
    if h >= 24:
        d, h = divmod(h, 24)
        return f"{d}d {h}h"
    return f"{h}h {m}m" if h else f"{m}m"


def early_offer(current: float, max_bid: float) -> float:
    """A tempting-but-safe offer to end an auction early: well above the current bid,
    comfortably under your max bid."""
    return round(min(max_bid * 0.85, max(current * 1.5, max_bid * 0.6)))


def format_alert(lst: Listing, t: Target, v: Verdict, ai: Optional[dict] = None, new_auction: bool = False,
                 over_stock: bool = False) -> str:
    e = html.escape
    lines = []
    if new_auction:
        lines.append(f"🆕 <b>NEW AUCTION</b> · ends in {_fmt_ends(lst.end_time)} · {lst.bid_count} bids · add to watchlist")
    elif lst.is_auction:
        lines.append(f"🔨 <b>AUCTION</b> · ends in {_fmt_ends(lst.end_time)} · {lst.bid_count} bids")
    else:
        lines.append("🟢 <b>BUY IT NOW</b>")
    lines.append(f"<b>{e(lst.title[:120])}</b>")
    lines.append(f"<i>{e(t.name)}</i>")
    ship = f"£{lst.shipping:.2f}" if lst.shipping is not None else "postage ?"
    lines.append(f"💷 £{lst.price:.2f} + {ship} = <b>£{lst.total:.2f}</b>")
    if t.category == "lot":
        lines.append(f"📦 Job lot: named brands worth ~£{v.resale:.0f} untested, sold one by one → net £{v.resale_net:.0f}")
        lines.append("🔍 Check the photos: the title rarely lists everything")
    elif t.working:
        lines.append(f"📈 Sells for ~£{t.expected_resale:.0f} working, ~£{t.untested_value:.0f} untested (UK sold)")
        if v.untested:
            lines.append(f"🎲 Valued at £{v.resale:.0f}: an even chance it works" if v.resale else "")
    else:
        resale_src = f"sold guide £{t.resale:.0f}"
        if t.market_resale:
            resale_src += f", live asks → £{t.market_resale:.0f}"
        lines.append(f"📈 Resale ~£{t.expected_resale:.0f} ({resale_src}) → net £{v.resale_net:.0f}")
    if t.per_week:
        lines.append(f"🔁 Sells ~{t.per_week:g} a week in the UK")
    elif t.sold_30d:
        lines.append(f"🔁 Sells ~{t.sold_30d:.0f}/month in the UK")
    if lst.is_auction:
        lines.append(f"🎯 <b>Max bid £{v.max_bid:.0f}</b> (est. profit at current bid £{v.profit:.0f})")
        if new_auction and v.max_bid:
            offer = early_offer(lst.price, v.max_bid)
            lines.append(f"💬 Early offer: message the seller offering <b>£{offer:.0f}</b> to end it now")
    else:
        lines.append(f"✅ Est. profit <b>£{v.profit:.0f}</b> · ROI {v.roi:.0%}")
    seller = e(lst.seller)
    if lst.feedback_score is not None:
        seller += f" ({lst.feedback_score}, {lst.feedback_pct or 0:.1f}%)"
    if lst.returns_accepted is True:
        seller += " · returns ✔"
    lines.append(f"👤 {seller}")
    if lst.condition:
        lines.append(f"🏷 {e(lst.condition)}")
    if over_stock:
        lines.append("📦 You're over your stock limit. Sell something first unless this is a standout")
    if v.flags:
        lines.append("⚠️ " + e(", ".join(v.flags)))
    if ai:
        icon = {"buy": "🤖✅", "maybe": "🤖🤔", "skip": "🤖⛔"}.get(ai.get("verdict"), "🤖")
        note = ai.get("summary") or ""
        reds = ai.get("red_flags") or []
        lines.append(f"{icon} {e(note[:220])}")
        if reds:
            lines.append("🚩 " + e("; ".join(reds)[:220]))
    return "\n".join(lines)


class Telegram:
    def __init__(self, token: Optional[str] = None, chat_id: Optional[str] = None):
        self.token = token or os.environ.get("TELEGRAM_BOT_TOKEN")
        self.chat_id = chat_id or os.environ.get("TELEGRAM_CHAT_ID")

    @property
    def configured(self) -> bool:
        return bool(self.token and self.chat_id)

    def updates(self, offset: int) -> list:
        """New messages sent to the bot since the last run."""
        if not self.configured:
            return []
        try:
            r = requests.get(f"https://api.telegram.org/bot{self.token}/getUpdates",
                             params={"offset": offset, "timeout": 0}, timeout=20)
            return r.json().get("result", []) if r.ok else []
        except (requests.RequestException, ValueError):
            print("Telegram: couldn't read commands this run")
            return []

    def send(self, text: str, url: Optional[str] = None, photo: Optional[str] = None) -> bool:
        if not self.configured:
            print("[telegram not configured]\n" + text + (f"\n{url}" if url else "") + "\n")
            return False
        markup = {"inline_keyboard": [[{"text": "Open on eBay", "url": url}]]} if url else None
        base = f"https://api.telegram.org/bot{self.token}"
        payload = {"chat_id": self.chat_id, "parse_mode": "HTML"}
        if markup:
            payload["reply_markup"] = markup
        for attempt in range(3):
            try:
                if photo and len(text) <= 1000:
                    r = requests.post(f"{base}/sendPhoto", json={**payload, "photo": photo, "caption": text}, timeout=20)
                    if r.ok:
                        return True
                r = requests.post(f"{base}/sendMessage",
                                  json={**payload, "text": text, "disable_web_page_preview": False}, timeout=20)
                if r.status_code == 429:
                    time.sleep(int((r.json().get("parameters") or {}).get("retry_after", 3)))
                    continue
                return r.ok
            except requests.RequestException as ex:
                print(f"Telegram error (attempt {attempt + 1}): {ex}")
                time.sleep(2 * (attempt + 1))
        return False
