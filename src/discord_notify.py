from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

import requests

MERCARI_EMBED_COLOR = 0xFF0211  # Mercari red
YAHOO_EMBED_COLOR = 0xFFCC00  # Yahoo Auctions gold


def _parse_color(raw_color: Any, default_color: int) -> int:
    if isinstance(raw_color, int):
        return raw_color
    if isinstance(raw_color, str):
        cleaned = raw_color.strip().lstrip("#")
        try:
            return int(cleaned, 16)
        except ValueError:
            pass
    return default_color


def build_item_embed(
    item: Any,
    rule_name: str,
    jpy_to_twd: float,
    fx_is_live: bool,
    card_image_mode: str = "large",
    embed_color: Any = None,
) -> dict[str, Any]:
    platform = getattr(item, "platform", "mercari")
    is_yahoo = platform == "yahoo_auctions"

    title = item.name if len(item.name) <= 250 else item.name[:247] + "..."
    twd_price = round(item.price_jpy * jpy_to_twd)
    fx_label = "即時" if fx_is_live else "預設"

    if is_yahoo:
        default_color = YAHOO_EMBED_COLOR
        buy_now_jpy = getattr(item, "buy_now_jpy", None)
        bid_count = int(getattr(item, "bid_count", 0) or 0)
        is_fixed = bool(getattr(item, "is_fixed_price", False))
        is_free_ship = bool(getattr(item, "is_free_shipping", False))
        is_fleamarket = bool(getattr(item, "is_fleamarket", False))
        is_store = bool(getattr(item, "is_store", False))

        price_label = "💰 直購價格" if is_fixed else "💰 目前出價"
        price_val = f"**¥{item.price_jpy:,}**"
        twd_val = f"**NT${twd_price:,}**"

        if buy_now_jpy and buy_now_jpy != item.price_jpy:
            buy_now_twd = round(buy_now_jpy * jpy_to_twd)
            price_val += f"\n⚡ 直購 **¥{buy_now_jpy:,}**"
            twd_val += f"\n(直購約 NT${buy_now_twd:,})"

        tags: list[str] = []
        if is_fixed:
            tags.append("直購")
        else:
            tags.append(f"競標中（{bid_count} 次出價）")
        if is_free_ship:
            tags.append("免運")
        if is_fleamarket:
            tags.append("Yahoo!フリマ")
        elif is_store:
            tags.append("商店賣家")

        status_text = "・".join(tags)
        site_footer = "Yahoo!オークション"
        link_text = f"[點此前往日本 Yahoo 拍賣查看]({item.url})"
    else:
        default_color = MERCARI_EMBED_COLOR
        price_label = "💰 日幣價格"
        price_val = f"**¥{item.price_jpy:,}**"
        twd_val = f"**NT${twd_price:,}**"
        status_text = "販售中（メルカリShops）" if getattr(item, "is_shop", False) else "販售中"
        if not getattr(item, "is_on_sale", True):
            status_text = getattr(item, "status", "") or "未知"
        site_footer = "Mercari JP"
        link_text = f"[點此前往煤爐查看]({item.url})"

    embed: dict[str, Any] = {
        "title": title,
        "url": item.url,
        "color": _parse_color(embed_color, default_color),
        "fields": [
            {
                "name": price_label,
                "value": price_val,
                "inline": True,
            },
            {
                "name": "💵 約合台幣",
                "value": twd_val,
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
                "value": link_text,
                "inline": False,
            },
        ],
        "footer": {
            "text": f"{site_footer} • 匯率 1 JPY ≈ {jpy_to_twd:.4f} TWD（{fx_label}） • ID: {item.item_id}"
        },
    }

    if item.image_url:
        if card_image_mode == "thumbnail":
            embed["thumbnail"] = {"url": item.image_url}
        else:
            embed["image"] = {"url": item.image_url}

    if getattr(item, "created_ts", 0) > 0:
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
        last_err: Exception | None = None
        for attempt in range(1, max_retries + 1):
            try:
                resp = self.session.post(
                    self.webhook_url,
                    json=payload,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                last_err = exc
                if attempt < max_retries:
                    time.sleep(min(2**attempt, 15))
                    continue
                raise RuntimeError(
                    f"Discord Webhook 網路請求失敗（已重試 {max_retries} 次）: {last_err}"
                ) from exc

            if resp.status_code in (200, 204):
                return
            if resp.status_code == 429:
                last_err = RuntimeError(f"HTTP 429: {resp.text[:200]}")
                retry_after = 2.0
                try:
                    retry_after = float(resp.json().get("retry_after", 2.0))
                except (ValueError, TypeError):
                    pass
                if attempt < max_retries:
                    time.sleep(min(retry_after + 0.3, 15.0))
                    continue
                break
            if resp.status_code in (500, 502, 503, 504):
                last_err = RuntimeError(
                    f"HTTP {resp.status_code}: {resp.text[:200]}"
                )
                if attempt < max_retries:
                    time.sleep(min(2**attempt, 15))
                    continue
                break
            raise RuntimeError(
                f"Discord Webhook 發送失敗 (HTTP {resp.status_code}): {resp.text[:300]}"
            )
        raise RuntimeError(
            f"Discord Webhook 超過重試次數（{max_retries} 次）: {last_err}"
        )

    def send_item(
        self,
        item: Any,
        rule_name: str,
        jpy_to_twd: float,
        fx_is_live: bool,
        card_image_mode: str = "large",
        embed_color: Any = None,
        mention: str | None = None,
    ) -> None:
        embed = build_item_embed(
            item=item,
            rule_name=rule_name,
            jpy_to_twd=jpy_to_twd,
            fx_is_live=fx_is_live,
            card_image_mode=card_image_mode,
            embed_color=embed_color,
        )
        platform = getattr(item, "platform", "mercari")
        username = "日拍監控小幫手" if platform == "yahoo_auctions" else "煤爐監控小幫手"
        payload: dict[str, Any] = {
            "username": username,
            "embeds": [embed],
        }
        mention_text = str(mention).strip() if mention else ""
        if mention_text:
            payload["content"] = mention_text
            payload["allowed_mentions"] = {"parse": ["everyone", "users", "roles"]}
        self._post_payload(payload)
        time.sleep(0.7)

    def send_test_message(self) -> None:
        payload = {
            "username": "日拍／煤爐監控小幫手",
            "embeds": [
                {
                    "title": "✅ Discord Webhook 連線測試成功！",
                    "description": "你的煤爐（Mercari JP）與日本 Yahoo 拍賣監控機器人已經可以正常推播通知到這個頻道了。",
                    "color": 0x2ECC71,
                    "timestamp": datetime.now(tz=timezone.utc).isoformat(),
                    "footer": {"text": "Mercari & Yahoo Auctions Watcher"},
                }
            ],
        }
        self._post_payload(payload)
