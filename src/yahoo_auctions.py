from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests

YAHOO_SEARCH_URL = "https://auctions.yahoo.co.jp/search/search"
RETRYABLE_HTTP_STATUSES = (429, 500, 502, 503, 504)


@dataclass
class YahooAuctionItem:
    item_id: str
    name: str
    price_jpy: int
    url: str
    image_url: str
    created_ts: int
    buy_now_jpy: int | None = None
    bid_count: int = 0
    is_fixed_price: bool = False
    is_free_shipping: bool = False
    is_fleamarket: bool = False
    is_store: bool = False
    end_time_str: str = ""
    platform: str = "yahoo_auctions"

    @property
    def is_on_sale(self) -> bool:
        return True

    @property
    def is_shop(self) -> bool:
        return self.is_store


def _parse_iso_ts(raw: Any) -> int:
    if not raw or not isinstance(raw, str):
        return 0
    try:
        return int(datetime.fromisoformat(raw).timestamp())
    except ValueError:
        return 0


def _to_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def build_yahoo_search_url(rule: dict[str, Any], page_size: int = 25) -> str:
    """Build a Yahoo Auctions Japan search URL from keyword or pasted search URL."""
    base_url = YAHOO_SEARCH_URL
    params: dict[str, str] = {}

    if rule.get("url"):
        parsed = urlparse(str(rule["url"]).strip())
        base_url = urlunparse(
            (
                parsed.scheme or "https",
                parsed.netloc or "auctions.yahoo.co.jp",
                parsed.path or "/search/search",
                "",
                "",
                "",
            )
        )
        for k, v in parse_qsl(parsed.query, keep_blank_values=False):
            params[k] = v

    if rule.get("keyword") is not None and str(rule["keyword"]).strip():
        params["p"] = str(rule["keyword"]).strip()

    exclude_terms: list[str] = []
    if params.get("ve"):
        exclude_terms.append(params["ve"].strip())
    if rule.get("exclude_keyword"):
        exclude_terms.append(str(rule["exclude_keyword"]).strip())
    if rule.get("exclude_keywords"):
        exclude_terms.extend(str(w).strip() for w in rule["exclude_keywords"] if str(w).strip())
    if exclude_terms:
        params["ve"] = " ".join(dict.fromkeys(exclude_terms))

    if rule.get("price_min") is not None:
        params["aucminprice"] = str(int(rule["price_min"]))
    if rule.get("price_max") is not None:
        params["aucmaxprice"] = str(int(rule["price_max"]))
    if rule.get("category_id") is not None and str(rule["category_id"]).strip():
        params["auccat"] = str(rule["category_id"]).strip()

    params.setdefault("exflg", "1")
    params.setdefault("b", "1")
    params["n"] = str(max(1, min(int(page_size), 100)))
    # Default to newest first for watcher mode unless explicitly overridden in config
    params["s1"] = str(rule.get("sort") or params.get("s1") or "new")
    params["o1"] = str(rule.get("order") or params.get("o1") or "d")

    return f"{base_url}?{urlencode(params)}"


def _extract_next_data(html: str) -> dict[str, Any]:
    marker = 'id="__NEXT_DATA__"'
    pos = html.find(marker)
    if pos == -1:
        raise RuntimeError("Yahoo 拍賣頁面缺少 __NEXT_DATA__，可能頁面改版或暫時被限流")
    start = html.find(">", pos)
    if start == -1:
        raise RuntimeError("無法定位 Yahoo 拍賣 __NEXT_DATA__ 起始標籤")
    end = html.find("</script>", start + 1)
    if end == -1:
        raise RuntimeError("無法定位 Yahoo 拍賣 __NEXT_DATA__ 結束標籤")
    return json.loads(html[start + 1 : end])


def _parse_yahoo_item(raw: dict[str, Any]) -> YahooAuctionItem:
    auction_id = str(raw.get("auctionId", "")).strip()
    price = _to_int(raw.get("price")) or 0
    buy_now = _to_int(raw.get("buyNowPrice"))
    bid_count = _to_int(raw.get("bidCount")) or 0
    seller = raw.get("seller") or {}
    seller_type = str(seller.get("type", "")).upper()

    return YahooAuctionItem(
        item_id=auction_id,
        name=str(raw.get("title", "(無標題)")).strip(),
        price_jpy=price,
        url=f"https://auctions.yahoo.co.jp/jp/auction/{auction_id}",
        image_url=str(raw.get("imageUrl") or "").strip(),
        created_ts=_parse_iso_ts(raw.get("startTime")),
        buy_now_jpy=buy_now if (buy_now and buy_now > 0) else None,
        bid_count=bid_count,
        is_fixed_price=bool(raw.get("isFixedPrice", False)),
        is_free_shipping=bool(raw.get("isFreeShipping", False)),
        is_fleamarket=(seller_type == "FLEAMARKET" or bool(raw.get("isFleamarketItem", False))),
        is_store=bool(seller.get("isStore", False)),
        end_time_str=str(raw.get("endTime") or ""),
    )


def _passes_local_filters(
    item: YahooAuctionItem,
    rule: dict[str, Any],
) -> bool:
    if not item.item_id:
        return False

    price_min = _to_int(rule.get("price_min"))
    price_max = _to_int(rule.get("price_max"))
    if price_min is not None and item.price_jpy < price_min:
        return False
    if price_max is not None and item.price_jpy > price_max:
        return False

    if rule.get("exclude_stores") and item.is_store:
        return False

    exclude_keywords: list[str] = []
    if rule.get("exclude_keyword"):
        exclude_keywords.extend(str(rule["exclude_keyword"]).split())
    if rule.get("exclude_keywords"):
        exclude_keywords.extend(str(w).strip() for w in rule["exclude_keywords"] if str(w).strip())

    if exclude_keywords:
        lower_name = item.name.lower()
        for word in exclude_keywords:
            if word and word.lower() in lower_name:
                return False

    return True


class YahooAuctionsClient:
    def __init__(self, timeout: int = 20, max_retries: int = 3) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "ja,zh-TW;q=0.8,en;q=0.5",
                "Referer": "https://auctions.yahoo.co.jp/",
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
            }
        )

    def search(
        self,
        rule: dict[str, Any],
        page_size: int = 25,
        default_only_on_sale: bool = True,  # kept for interface parity
    ) -> tuple[list[YahooAuctionItem], int]:
        url = build_yahoo_search_url(rule, page_size=page_size)
        last_err: Exception | None = None

        for attempt in range(1, self.max_retries + 1):
            try:
                resp = self.session.get(url, timeout=self.timeout)
            except requests.RequestException as exc:
                last_err = exc
                if attempt < self.max_retries:
                    time.sleep(2**attempt)
                    continue
                break

            if resp.status_code == 200:
                try:
                    data = _extract_next_data(resp.text)
                except json.JSONDecodeError as exc:
                    last_err = exc
                    if attempt < self.max_retries:
                        time.sleep(2**attempt)
                        continue
                    break

                listing = (
                    data.get("props", {})
                    .get("pageProps", {})
                    .get("initialState", {})
                    .get("search", {})
                    .get("items", {})
                    .get("listing", {})
                )
                raw_items = listing.get("items") or []
                num_found = _to_int(listing.get("totalResultsAvailable")) or len(raw_items)
                parsed = [_parse_yahoo_item(it) for it in raw_items if isinstance(it, dict)]
                filtered = [it for it in parsed if _passes_local_filters(it, rule)]
                return filtered, num_found

            if resp.status_code in RETRYABLE_HTTP_STATUSES:
                last_err = RuntimeError(f"Yahoo 拍賣 HTTP {resp.status_code}")
                if attempt < self.max_retries:
                    time.sleep(2**attempt)
                    continue
                break

            # Non-retryable HTTP status (e.g. 400 / 403 / 404) -> fail fast
            raise RuntimeError(f"Yahoo 拍賣 HTTP {resp.status_code}")

        raise RuntimeError(f"Yahoo 拍賣搜尋失敗（已重試 {self.max_retries} 次）: {last_err}")
