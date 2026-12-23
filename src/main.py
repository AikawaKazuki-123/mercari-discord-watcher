from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Any

import yaml

from src.discord_notify import DiscordWebhookNotifier
from src.fx import get_jpy_to_twd_rate
from src.mercari import MercariClient
from src.state import SeenStateStore
from src.yahoo_auctions import YahooAuctionsClient


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except OSError:
                pass


def _load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _load_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"找不到設定檔：{path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError("config.yaml 格式錯誤，根層級必須為物件")
    return data


def _resolve_webhook_url(rule: dict[str, Any], default_webhook: str) -> str:
    env_name = rule.get("webhook_env")
    if env_name:
        val = os.environ.get(str(env_name), "").strip()
        if val:
            return val
    if rule.get("webhook_url"):
        return str(rule["webhook_url"]).strip()
    return default_webhook


def _detect_site(rule: dict[str, Any]) -> str:
    explicit = str(rule.get("site") or "").strip().lower()
    if explicit in ("yahoo", "yahoo_auctions", "yahoo_auction", "yafuoku", "auctions"):
        return "yahoo_auctions"
    if explicit in ("mercari", "mercari_jp"):
        return "mercari"
    url = str(rule.get("url") or "").lower()
    if "auctions.yahoo.co.jp" in url:
        return "yahoo_auctions"
    return "mercari"


def _print_item_preview(item: Any, jpy_to_twd: float) -> None:
    twd = round(item.price_jpy * jpy_to_twd)
    platform = getattr(item, "platform", "mercari")
    if platform == "yahoo_auctions":
        tag = " [Yahoo!フリマ]" if getattr(item, "is_fleamarket", False) else " [Yahoo拍賣]"
    else:
        tag = " [Shops]" if getattr(item, "is_shop", False) else " [煤爐]"
    print(f"    - ¥{item.price_jpy:,} (約 NT${twd:,}){tag} | {item.name}")
    print(f"      {item.url}")


def main() -> int:
    _configure_stdio()

    parser = argparse.ArgumentParser(description="日本煤爐 & Yahoo拍賣 Discord 監控爬蟲")
    parser.add_argument("--config", default="config.yaml", help="設定檔路徑（預設 config.yaml）")
    parser.add_argument(
        "--state", default="state/seen_items.json", help="已通知商品紀錄檔路徑"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="測試模式：實際爬取並印出結果，但不發送 Discord 也不修改去重紀錄",
    )
    parser.add_argument(
        "--test-webhook",
        action="store_true",
        help="發送一則測試卡片到 Discord Webhook 以驗證連線",
    )
    args = parser.parse_args()

    project_root = Path.cwd()
    _load_dotenv(project_root / ".env")

    default_webhook = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()

    if args.test_webhook:
        if not default_webhook:
            print("❌ 找不到 DISCORD_WEBHOOK_URL！請先設定 .env 或環境變數。", file=sys.stderr)
            return 1
        DiscordWebhookNotifier(default_webhook).send_test_message()
        print("✅ 測試訊息已發送到 Discord 頻道！")
        return 0

    config = _load_config(Path(args.config))
    settings = config.get("settings") or {}
    searches = config.get("searches") or []

    enabled_rules = [r for r in searches if isinstance(r, dict) and r.get("enabled", True)]
    if not enabled_rules:
        print("⚠️ config.yaml 中沒有任何已啟用（enabled: true）的監控規則。")
        return 0

    fetch_limit = int(settings.get("fetch_limit", 25))
    initial_notify_limit = int(settings.get("initial_notify_limit", 3))
    max_notify_per_rule = int(settings.get("max_notify_per_rule", 10))
    default_only_on_sale = bool(settings.get("only_on_sale", True))
    fallback_rate = float(settings.get("fallback_jpy_to_twd", 0.215))
    card_image_mode = str(settings.get("card_image_mode", "large"))
    request_delay = float(settings.get("request_delay_seconds", 1.5))

    jpy_to_twd, fx_is_live = get_jpy_to_twd_rate(fallback_rate=fallback_rate)
    fx_tag = "即時" if fx_is_live else "備用預設"
    print(f"💱 匯率：1 JPY ≈ {jpy_to_twd:.4f} TWD（{fx_tag}）")

    if not args.dry_run and not default_webhook:
        missing_webhooks = [
            r.get("name", "未命名規則")
            for r in enabled_rules
            if not _resolve_webhook_url(r, default_webhook)
        ]
        if missing_webhooks:
            print(
                "❌ 未設定 DISCORD_WEBHOOK_URL（如果只是想先本機測試爬取，請加上 --dry-run）。",
                file=sys.stderr,
            )
            return 1

    mercari_client = MercariClient()
    yahoo_client = YahooAuctionsClient()
    state_store = SeenStateStore(Path(args.state))
    notifiers: dict[str, DiscordWebhookNotifier] = {}

    total_sent = 0
    failed_fetches: list[tuple[str, str]] = []
    failed_sends: list[tuple[str, str, str]] = []

    for idx, rule in enumerate(enabled_rules):
        rule_name = str(rule.get("name") or f"規則 #{idx + 1}")
        rule_key = str(rule.get("id") or rule_name)
        site = _detect_site(rule)
        site_label = "日本 Yahoo 拍賣" if site == "yahoo_auctions" else "煤爐"

        print(f"\n🔍 [{idx + 1}/{len(enabled_rules)}] 檢查規則（{site_label}）：{rule_name}")
        try:
            if site == "yahoo_auctions":
                items, num_found = yahoo_client.search(
                    rule=rule,
                    page_size=fetch_limit,
                    default_only_on_sale=default_only_on_sale,
                )
            else:
                items, num_found = mercari_client.search(
                    rule=rule,
                    page_size=fetch_limit,
                    default_only_on_sale=default_only_on_sale,
                )
        except Exception as exc:
            failed_fetches.append((rule_name, str(exc)))
            print(f"  ❌ 抓取失敗：{exc}", file=sys.stderr)
            continue

        print(f"  📦 {site_label}總計命中約 {num_found:,} 筆，本次取得並通過篩選：{len(items)} 筆")

        is_first_run = state_store.is_new_rule(rule_key)
        unseen_items = [it for it in items if not state_store.is_seen(rule_key, it.item_id)]

        if is_first_run:
            to_notify = unseen_items[: max(0, initial_notify_limit)]
            baseline_only = unseen_items[max(0, initial_notify_limit) :]
            print(
                f"  🆕 首次建立此規則：預計先推播最新 {len(to_notify)} 筆，"
                f"其餘 {len(baseline_only)} 筆標記為已看過避免洗版。"
            )
        else:
            to_notify = unseen_items[: max(0, max_notify_per_rule)]
            baseline_only = unseen_items[max(0, max_notify_per_rule) :]
            print(f"  ✨ 發現 {len(unseen_items)} 筆新上架商品，本次推播 {len(to_notify)} 筆。")

        if args.dry_run:
            mention_text = str(rule.get("mention") or "").strip()
            if mention_text and to_notify:
                print(f"  🔔 此規則推播時會標記：{mention_text}")
            for item in to_notify:
                _print_item_preview(item, jpy_to_twd)
        else:
            state_store.ensure_rule(rule_key)
            for item in baseline_only:
                state_store.mark_seen(rule_key, item.item_id)

            webhook_url = _resolve_webhook_url(rule, default_webhook)
            if webhook_url not in notifiers:
                notifiers[webhook_url] = DiscordWebhookNotifier(webhook_url)
            notifier = notifiers[webhook_url]

            # Send oldest-of-the-new first so newest appears at the bottom in Discord
            for item in reversed(to_notify):
                try:
                    notifier.send_item(
                        item=item,
                        rule_name=rule_name,
                        jpy_to_twd=jpy_to_twd,
                        fx_is_live=fx_is_live,
                        card_image_mode=card_image_mode,
                        embed_color=rule.get("color"),
                        mention=rule.get("mention"),
                    )
                    state_store.mark_seen(rule_key, item.item_id)
                    total_sent += 1
                    _print_item_preview(item, jpy_to_twd)
                except Exception as exc:
                    failed_sends.append((rule_name, item.item_id, str(exc)))
                    print(f"  ❌ Discord 發送失敗 ({item.item_id})：{exc}", file=sys.stderr)

        if idx < len(enabled_rules) - 1 and request_delay > 0:
            time.sleep(request_delay)

    if not args.dry_run:
        state_store.save()

    has_errors = bool(failed_fetches or failed_sends)
    if has_errors:
        print("\n⚠️ 本次執行發生部分錯誤摘要：", file=sys.stderr)
        if failed_fetches:
            print(f"  - 規則抓取失敗：{len(failed_fetches)}/{len(enabled_rules)} 組", file=sys.stderr)
            for name, err in failed_fetches:
                print(f"    • {name}: {err}", file=sys.stderr)
        if failed_sends:
            print(f"  - Discord 推播失敗：{len(failed_sends)} 筆", file=sys.stderr)
            for name, item_id, err in failed_sends:
                print(f"    • [{name}] {item_id}: {err}", file=sys.stderr)

    if not args.dry_run:
        if has_errors:
            print(f"\n⚠️ 已保存成功項目的狀態（本次共成功推播 {total_sent} 筆），因存在錯誤回傳非 0。")
        else:
            print(f"\n✅ 完成！本次共推播 {total_sent} 筆新商品到 Discord。")
    else:
        print("\n✅ Dry-run 測試完成！（未發送 Discord，也未寫入 state/seen_items.json）")

    return 1 if has_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
