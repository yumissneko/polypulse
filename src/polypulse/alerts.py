"""Optional zero-cost Discord/Telegram alerts for top probability shocks."""

from __future__ import annotations

import json
import os

import requests

from polypulse import config


def format_alert_message(min_abs_delta_pp: float = 12.0) -> str | None:
    """Format a compact markdown alert if any recent active shock exceeds threshold."""
    path = config.SUMMARIES_DIR / "driver_explanations.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    big = [i for i in data.get("items", []) if abs(float(i.get("delta_pp", 0))) >= min_abs_delta_pp]
    if not big:
        return None

    lines = ["**PolyPulse Shock Alert**"]
    for item in big[:3]:
        lines.append(
            f"- **{item['delta_pp']:+.1f} pp** `{item['driver_tag']}` — "
            f"{item['question']} ({item['price_before']*100:.0f}% -> {item['price_after']*100:.0f}%)"
        )
    return "\n".join(lines)


def send_alerts() -> None:
    msg = format_alert_message()
    if not msg:
        print("No shocks above alert threshold.")
        return

    discord_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    if discord_url:
        resp = requests.post(discord_url, json={"content": msg}, timeout=10)
        print(f"Discord alert status: {resp.status_code}")

    tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if tg_token and tg_chat:
        url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
        resp = requests.post(url, json={"chat_id": tg_chat, "text": msg}, timeout=10)
        print(f"Telegram alert status: {resp.status_code}")

    if not discord_url and not (tg_token and tg_chat):
        print("No alert webhooks configured; skipping notification.")


if __name__ == "__main__":
    send_alerts()
