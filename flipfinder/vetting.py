"""Optional AI second opinion on a promising listing, using Claude.

Only runs when ANTHROPIC_API_KEY is set. Reads the title, description and main
photo, and returns {"verdict": "buy|maybe|skip", "summary": str, "red_flags": [..]}.
"""
from __future__ import annotations

import json
import os
import re
from typing import Optional

import requests

from .config import Target
from .scoring import Listing, Verdict

PROMPT = """You are helping a UK reseller decide whether a second-hand eBay listing is worth buying to resell.

Target product: {target}
Typical UK resale for a working example: about £{resale:.0f}
Listing title: {title}
Condition field: {condition}
Price incl. postage: £{total:.2f} ({kind})
Seller: {seller} (feedback {fb})
Returns accepted: {returns}
Description (may be truncated):
\"\"\"{desc}\"\"\"

First decide: is this listing the actual {target} itself, or only something that mentions it
(an accessory, part, case, foam, manual, advert, print, poster, tool, "compatible"/"for" item,
or a different product)? If it is not the actual item, the verdict MUST be "skip".
For clothing: it must be MEN'S, genuine, in good or better condition (no stains, holes, heavy wear);
otherwise "skip".
Then check for: wrong model or variant, missing parts (e.g. body only when a lens is expected), faults
hidden in the description, signs of fakes, damage visible in the photo, and anything that makes
the resale estimate unrealistic. Be brief and practical.

Reply with ONLY a JSON object:
{{"verdict": "buy" | "maybe" | "skip", "summary": "<one sentence>", "red_flags": ["<short>", ...]}}"""


def vet(lst: Listing, t: Target, v: Verdict, model: str) -> Optional[dict]:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    text = PROMPT.format(
        target=t.name, resale=t.expected_resale, title=lst.title, condition=lst.condition or "n/a",
        total=lst.total, kind="auction" if lst.is_auction else "buy it now", seller=lst.seller,
        fb=f"{lst.feedback_score}, {lst.feedback_pct}%" if lst.feedback_score is not None else "unknown",
        returns={True: "yes", False: "no", None: "unknown"}[lst.returns_accepted],
        desc=(lst.description or "(none)")[:3000],
    )
    content = [{"type": "text", "text": text}]
    if lst.image:
        content.insert(0, {"type": "image", "source": {"type": "url", "url": lst.image}})
    try:
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": model, "max_tokens": 300, "messages": [{"role": "user", "content": content}]},
            timeout=60,
        )
        if r.status_code != 200 and lst.image:
            # retry without the photo (some image hosts block fetching)
            content = [c for c in content if c["type"] == "text"]
            r = requests.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                json={"model": model, "max_tokens": 300, "messages": [{"role": "user", "content": content}]},
                timeout=60,
            )
        r.raise_for_status()
        out = "".join(b.get("text", "") for b in r.json().get("content", []))
        m = re.search(r"\{.*\}", out, re.S)
        return json.loads(m.group(0)) if m else None
    except (requests.RequestException, ValueError) as ex:
        print(f"AI vetting failed: {ex}")
        return None
