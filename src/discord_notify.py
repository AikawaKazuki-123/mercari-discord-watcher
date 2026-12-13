from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

import requests

from src.mercari import MercariItem

DEFAULT_EMBED_COLOR = 0xFF0211  # Mercari red


def _parse_color(raw_color: Any) -> int:
    if isinstance(raw_color, int):
        return raw_color
    if isinstance(raw_color, str):
        cleaned = raw_color.strip().lstrip("#")
        try:
            return int(cleaned, 16)
        except ValueError:
            pass
    return DEFAULT_EMBED_COLOR


def build_item_embed(
    item: MercariItem,
    rule_name: str,
    jpy_to_twd: float,
    fx_is_live: bool,
    card_image_mode: str = "large",
    embed_color: Any = None,
) -> dict[str, Any]:
    title = item.name if len(item.name) <= 250 else item.name[:247] + "..."
    twd_price = round(item.price_jpy * jpy_to_twd)
    status_text = "販售中（メルカリShops）" if item.is_shop else "販售中"
    if not item.is_on_sale:
        status_text = item.status or "未知"

    fx_label = "即時" if fx_is_live else "預設"
    embed: dict[str, Any] = {
        "title": title,
        "url": item.url,
        "color": _parse_color(embed_color),
        "fields": [
            {
                "name": "💰 日幣價格",
                "value": f"**¥{item.price_jpy:,}**",
                "inline": True,
            },
            {
                "name": "💵 約合台幣",
                "value": f"**NT${twd_price:,}**",
                "inline": True,
            },
            {
                "name": "🏷️ 商品狀態",
                "value": status_text,
                "inline": True,
            },
            {
                "name": "📌 命中規則",
                "value": rule_name,
                "inline": False,
            },
            {
                "name": "🔗 商品連結",
                "value": f"[點此前往煤爐查看]({item.url})",
                "inline": False,
            },
        ],
        "footer": {
            "text": f"Mercari JP • 匯率 1 JPY ≈ {jpy_to_twd:.4f} TWD（{fx_label}） • ID: {item.item_id}"
        },
    }

    if item.image_url:
        if card_image_mode == "thumbnail":
            embed["thumbnail"] = {"url": item.image_url}
        else:
            embed["image"] = {"url": item.image_url}

    if item.created_ts > 0:
        embed["timestamp"] = datetime.fromtimestamp(
            item.created_ts, tz=timezone.utc
        ).isoformat()

    return embed


class DiscordWebhookNotifier:
    def __init__(self, webhook_url: str, timeout: int = 15) -> None:
        self.webhook_url = webhook_url.strip()
        self.timeout = timeout
        self.session = requests.Session()

    def _post_payload(self, payload: dict[str, Any], max_retries: int = 4) -> None:
        for attempt in range(1, max_retries + 1):
            resp = self.session.post(
                self.webhook_url,
                json=payload,
                timeout=self.timeout,
            )
            if resp.status_code in (200, 204):
                return
            if resp.status_code == 429:
                retry_after = 2.0
                try:
                    retry_after = float(resp.json().get("retry_after", 2.0))
                except (ValueError, TypeError):
                    pass
                time.sleep(min(retry_after + 0.3, 15.0))
                continue
            if resp.status_code in (500, 502, 503, 504) and attempt < max_retries:
                time.sleep(2**attempt)
                continue
            raise RuntimeError(
                f"Discord Webhook 發送失敗 (HTTP {resp.status_code}): {resp.text[:300]}"
            )
        raise RuntimeError("Discord Webhook 超過重試次數（持續觸發限流）")

    def send_item(
        self,
        item: MercariItem,
        rule_name: str,
        jpy_to_twd: float,
        fx_is_live: bool,
        card_image_mode: str = "large",
        embed_color: Any = None,
    ) -> None:
        embed = build_item_embed(
            item=item,
            rule_name=rule_name,
            jpy_to_twd=jpy_to_twd,
            fx_is_live=fx_is_live,
            card_image_mode=card_image_mode,
            embed_color=embed_color,
        )
        payload = {
            "username": "煤爐監控小幫手",
            "embeds": [embed],
        }
        self._post_payload(payload)
        time.sleep(0.7)

    def send_test_message(self) -> None:
        payload = {
            "username": "煤爐監控小幫手",
            "embeds": [
                {
                    "title": "✅ Discord Webhook 連線測試成功！",
                    "description": "你的煤爐（Mercari JP）監控機器人已經可以正常推播通知到這個頻道了。",
                    "color": 0x2ECC71,
                    "timestamp": datetime.now(tz=timezone.utc).isoformat(),
                    "footer": {"text": "Mercari Discord Watcher"},
                }
            ],
        }
        self._post_payload(payload)
