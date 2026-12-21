"""Telegram commands, read at the start of each scan (so replies can take 10 minutes or so).

  /stock 334    set what is tied up in unsold stock (£)
  /stock +22    you bought something for £22      /stock -16   you sold something that cost £16
  /pause  /resume  /status
"""
from __future__ import annotations

import re


def reply_to(text: str, state, limit) -> str | None:
    """Apply one command and return the answer (None if it isn't a command)."""
    m = re.match(r"\s*/(stock|pause|resume|status)(?:@\w+)?\s*([+-]?)\s*£?\s*(\d+(?:\.\d+)?)?\s*$", text or "", re.I)
    if not m:
        return None
    cmd, sign, num = m[1].lower(), m[2], m[3]
    d = state.data
    if cmd == "stock" and num:
        n = float(num)
        d["stock"] = round(max(0.0, (d.get("stock") or 0) + (n if sign == "+" else -n)) if sign else n, 2)
    elif cmd in ("pause", "resume"):
        d["paused"] = cmd == "pause"
    tied = d.get("stock")
    if tied is None:
        line = "Stock not set. Send /stock and the amount tied up in unsold items."
    elif limit is not None and tied > limit:
        line = f"£{tied:.0f} tied up, over your £{limit:.0f} limit: only standout deals will alert."
    else:
        line = f"£{tied:.0f} tied up" + (f", £{limit - tied:.0f} left to spend." if limit is not None else ".")
    return ("⏸ Alerts paused. " if d.get("paused") else "▶️ Alerts on. ") + line


def handle_commands(tg, state, s) -> None:
    limit = (s.raw.get("stock") or {}).get("limit")
    for up in tg.updates(state.data.get("tg_offset", 0)):
        state.data["tg_offset"] = up["update_id"] + 1
        msg = up.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != str(tg.chat_id):
            continue  # only the owner's chat counts
        ans = reply_to(msg.get("text", ""), state, limit)
        if ans:
            tg.send(ans)
