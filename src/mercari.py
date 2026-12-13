from __future__ import annotations

import base64
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

SEARCH_ENDPOINT = "https://api.mercari.jp/v2/entities:search"

SORT_MAP = {
    "created_time": "SORT_CREATED_TIME",
    "price": "SORT_PRICE",
    "score": "SORT_SCORE",
    "num_likes": "SORT_NUM_LIKES",
    "SORT_CREATED_TIME": "SORT_CREATED_TIME",
    "SORT_PRICE": "SORT_PRICE",
    "SORT_SCORE": "SORT_SCORE",
    "SORT_NUM_LIKES": "SORT_NUM_LIKES",
}

ORDER_MAP = {
    "desc": "ORDER_DESC",
    "asc": "ORDER_ASC",
    "ORDER_DESC": "ORDER_DESC",
    "ORDER_ASC": "ORDER_ASC",
}

STATUS_MAP = {
    "on_sale": "STATUS_ON_SALE",
    "sold_out": "STATUS_SOLD_OUT",
    "trading": "STATUS_SOLD_OUT",
    "STATUS_ON_SALE": "STATUS_ON_SALE",
    "STATUS_SOLD_OUT": "STATUS_SOLD_OUT",
}

ITEM_TYPE_MAP = {
    "mercari": "ITEM_TYPE_MERCARI",
    "beyond": "ITEM_TYPE_BEYOND",
    "ITEM_TYPE_MERCARI": "ITEM_TYPE_MERCARI",
    "ITEM_TYPE_BEYOND": "ITEM_TYPE_BEYOND",
}


@dataclass
class MercariItem:
    item_id: str
    name: str
    price_jpy: int
    status: str
    item_type: str
    url: str
    image_url: str
    created_ts: int
    updated_ts: int

    @property
    def is_on_sale(self) -> bool:
        return self.status == "ITEM_STATUS_ON_SALE"

    @property
    def is_shop(self) -> bool:
        return self.item_type == "ITEM_TYPE_BEYOND"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def generate_dpop(url: str, method: str = "POST") -> str:
    """Generate a fresh ES256 DPoP JWT for Mercari JP API requests."""
    private_key = ec.generate_private_key(ec.SECP256R1())
    pub_numbers = private_key.public_key().public_numbers()

    header = {
        "typ": "dpop+jwt",
        "alg": "ES256",
        "jwk": {
            "crv": "P-256",
            "kty": "EC",
            "x": _b64url(pub_numbers.x.to_bytes(32, "big")),
            "y": _b64url(pub_numbers.y.to_bytes(32, "big")),
        },
    }
    payload = {
        "iat": int(time.time()),
        "jti": str(uuid.uuid4()),
        "htu": url,
        "htm": method.upper(),
        "uuid": str(uuid.uuid4()),
    }

    header_b64 = _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")

    der_sig = private_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_sig)
    raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    sig_b64 = _b64url(raw_sig)
    return f"{header_b64}.{payload_b64}.{sig_b64}"


def _parse_int_list(values: list[str]) -> list[int]:
    result: list[int] = []
    for raw in values:
        for part in raw.split(","):
            part = part.strip()
            if part.isdigit():
                val = int(part)
                if val not in result:
                    result.append(val)
    return result


def _parse_str_list(values: list[str]) -> list[str]:
    result: list[str] = []
    for raw in values:
        for part in raw.split(","):
            part = part.strip()
            if part and part not in result:
                result.append(part)
    return result


def _parse_single_int(values: list[str]) -> int | None:
    for raw in values:
        raw = raw.strip()
        if raw.isdigit():
            return int(raw)
    return None


def parse_mercari_search_url(url: str) -> dict[str, Any]:
    """Parse a jp.mercari.com/search?... URL into Mercari searchCondition fields."""
    parsed = urlparse(url.strip())
    qs = parse_qs(parsed.query, keep_blank_values=False)

    cond: dict[str, Any] = {}

    if "keyword" in qs:
        cond["keyword"] = qs["keyword"][0]
    if "exclude_keyword" in qs:
        cond["excludeKeyword"] = qs["exclude_keyword"][0]

    price_min = _parse_single_int(qs.get("price_min", []))
    if price_min is not None:
        cond["priceMin"] = price_min

    price_max = _parse_single_int(qs.get("price_max", []))
    if price_max is not None:
        cond["priceMax"] = price_max

    int_list_mappings = {
        "category_id": "categoryId",
        "brand_id": "brandId",
        "size_id": "sizeId",
        "item_condition_id": "itemConditionId",
        "shipping_payer_id": "shippingPayerId",
        "color_id": "colorId",
    }
    for qp, api_key in int_list_mappings.items():
        vals = _parse_int_list(qs.get(qp, []))
        if vals:
            cond[api_key] = vals

    str_list_mappings = {
        "shipping_method": "shippingMethod",
        "seller_id": "sellerId",
        "shop_id": "shopIds",
    }
    for qp, api_key in str_list_mappings.items():
        vals = _parse_str_list(qs.get(qp, []))
        if vals:
            cond[api_key] = vals

    if "status" in qs:
        statuses: list[str] = []
        for raw in qs["status"]:
            for part in raw.replace("|", ",").split(","):
                mapped = STATUS_MAP.get(part.strip())
                if mapped and mapped not in statuses:
                    statuses.append(mapped)
        if statuses:
            cond["status"] = statuses

    if "item_types" in qs:
        itypes: list[str] = []
        for raw in qs["item_types"]:
            for part in raw.split(","):
                mapped = ITEM_TYPE_MAP.get(part.strip())
                if mapped and mapped not in itypes:
                    itypes.append(mapped)
        if itypes:
            cond["itemTypes"] = itypes

    return cond


def build_search_condition(rule: dict[str, Any], default_only_on_sale: bool = True) -> dict[str, Any]:
    """Combine a Mercari search URL (optional) and explicit config overrides."""
    condition: dict[str, Any] = {
        "keyword": "",
        "excludeKeyword": "",
        "sort": "SORT_CREATED_TIME",
        "order": "ORDER_DESC",
        "status": [],
        "sizeId": [],
        "categoryId": [],
        "brandId": [],
        "sellerId": [],
        "priceMin": 0,
        "priceMax": 0,
        "itemConditionId": [],
        "shippingPayerId": [],
        "shippingFromArea": [],
        "shippingMethod": [],
        "colorId": [],
        "hasCoupon": False,
        "attributes": [],
        "itemTypes": [],
        "skuIds": [],
        "shopIds": [],
    }

    if rule.get("url"):
        parsed_cond = parse_mercari_search_url(str(rule["url"]))
        condition.update(parsed_cond)

    if rule.get("keyword") is not None and str(rule["keyword"]).strip():
        condition["keyword"] = str(rule["keyword"]).strip()

    exclude_terms: list[str] = []
    if condition.get("excludeKeyword"):
        exclude_terms.append(str(condition["excludeKeyword"]).strip())
    if rule.get("exclude_keyword"):
        exclude_terms.append(str(rule["exclude_keyword"]).strip())
    if rule.get("exclude_keywords"):
        exclude_terms.extend(str(w).strip() for w in rule["exclude_keywords"] if str(w).strip())
    if exclude_terms:
        condition["excludeKeyword"] = " ".join(dict.fromkeys(exclude_terms))

    if rule.get("price_min") is not None:
        condition["priceMin"] = int(rule["price_min"])
    if rule.get("price_max") is not None:
        condition["priceMax"] = int(rule["price_max"])

    if rule.get("sort"):
        condition["sort"] = SORT_MAP.get(str(rule["sort"]), "SORT_CREATED_TIME")
    if rule.get("order"):
        condition["order"] = ORDER_MAP.get(str(rule["order"]), "ORDER_DESC")

    only_on_sale = rule.get("only_on_sale", default_only_on_sale)
    if only_on_sale:
        condition["status"] = ["STATUS_ON_SALE"]

    return condition


def _parse_item(raw: dict[str, Any]) -> MercariItem:
    item_id = str(raw.get("id", "")).strip()
    item_type = str(raw.get("itemType", "ITEM_TYPE_MERCARI"))
    if item_type == "ITEM_TYPE_BEYOND":
        url = f"https://jp.mercari.com/shops/product/{item_id}"
    else:
        url = f"https://jp.mercari.com/item/{item_id}"

    thumbnails = raw.get("thumbnails") or []
    image_url = str(thumbnails[0]) if thumbnails else ""

    try:
        price_jpy = int(raw.get("price", 0))
    except (TypeError, ValueError):
        price_jpy = 0

    try:
        created_ts = int(raw.get("created", 0))
    except (TypeError, ValueError):
        created_ts = 0

    try:
        updated_ts = int(raw.get("updated", 0))
    except (TypeError, ValueError):
        updated_ts = 0

    return MercariItem(
        item_id=item_id,
        name=str(raw.get("name", "(無標題)")).strip(),
        price_jpy=price_jpy,
        status=str(raw.get("status", "")),
        item_type=item_type,
        url=url,
        image_url=image_url,
        created_ts=created_ts,
        updated_ts=updated_ts,
    )


def _passes_local_filters(
    item: MercariItem,
    condition: dict[str, Any],
    only_on_sale: bool,
    exclude_keywords: list[str],
) -> bool:
    if not item.item_id:
        return False
    if only_on_sale and not item.is_on_sale:
        return False

    price_min = int(condition.get("priceMin") or 0)
    price_max = int(condition.get("priceMax") or 0)
    if price_min > 0 and item.price_jpy < price_min:
        return False
    if price_max > 0 and item.price_jpy > price_max:
        return False

    if exclude_keywords:
        lower_name = item.name.lower()
        for word in exclude_keywords:
            if word and word.lower() in lower_name:
                return False

    return True


class MercariClient:
    def __init__(self, timeout: int = 20, max_retries: int = 3) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = requests.Session()
        self.session.headers.update(
            {
                "X-Platform": "web",
                "Content-Type": "application/json",
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "ja,zh-TW;q=0.8,en;q=0.5",
                "Origin": "https://jp.mercari.com",
                "Referer": "https://jp.mercari.com/",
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
        default_only_on_sale: bool = True,
    ) -> tuple[list[MercariItem], int]:
        condition = build_search_condition(rule, default_only_on_sale=default_only_on_sale)
        only_on_sale = bool(rule.get("only_on_sale", default_only_on_sale))

        exclude_keywords: list[str] = []
        if condition.get("excludeKeyword"):
            exclude_keywords.extend(str(condition["excludeKeyword"]).split())
        if rule.get("exclude_keywords"):
            exclude_keywords.extend(str(w).strip() for w in rule["exclude_keywords"] if str(w).strip())

        body = {
            "userId": "",
            "pageSize": max(1, min(int(page_size), 120)),
            "pageToken": "",
            "searchSessionId": uuid.uuid4().hex,
            "source": "BaseSerp",
            "indexRouting": "INDEX_ROUTING_UNSPECIFIED",
            "thumbnailTypes": [],
            "searchCondition": condition,
            "serviceFrom": "suruga",
            "withItemBrand": True,
            "withItemSize": False,
            "withItemPromotions": True,
            "withItemSizes": True,
            "withShopname": False,
            "useDynamicAttribute": True,
            "withSuggestedItems": False,
            "withOfferPricePromotion": True,
            "withProductSuggest": False,
            "withParentProducts": False,
            "withProductArticles": False,
            "withSearchConditionId": False,
            "withAuction": True,
        }

        last_err: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            headers = {"DPoP": generate_dpop(SEARCH_ENDPOINT, "POST")}
            try:
                resp = self.session.post(
                    SEARCH_ENDPOINT,
                    headers=headers,
                    json=body,
                    timeout=self.timeout,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    raw_items = data.get("items") or []
                    num_found = int(data.get("meta", {}).get("numFound", 0) or 0)
                    parsed = [_parse_item(it) for it in raw_items]
                    filtered = [
                        it
                        for it in parsed
                        if _passes_local_filters(it, condition, only_on_sale, exclude_keywords)
                    ]
                    return filtered, num_found

                if resp.status_code in (429, 500, 502, 503, 504):
                    wait_sec = 2**attempt
                    last_err = RuntimeError(
                        f"Mercari API HTTP {resp.status_code}: {resp.text[:200]}"
                    )
                    if attempt < self.max_retries:
                        time.sleep(wait_sec)
                        continue
                else:
                    raise RuntimeError(
                        f"Mercari API HTTP {resp.status_code}: {resp.text[:300]}"
                    )
            except requests.RequestException as exc:
                last_err = exc
                if attempt < self.max_retries:
                    time.sleep(2**attempt)
                    continue

        raise RuntimeError(f"Mercari API 搜尋失敗（已重試 {self.max_retries} 次）: {last_err}")
