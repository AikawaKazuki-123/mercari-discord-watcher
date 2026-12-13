# 煤爐 (Mercari JP) Discord 監控小幫手

透過 **GitHub Actions + Discord Webhook**，免開電腦、免費定時監控日本煤爐（`jp.mercari.com`）新上架商品，並推播完整商品卡片到你的 Discord 頻道。

## 功能特色
- **雙模式條件設定**：支援直接寫「關鍵字 + 價格區間」，或直接貼「日本煤爐搜尋頁網址」（自動保留分類、成色、品牌、運費等篩選條件）。
- **只看販售中**：預設過濾已售出與交易中商品，且本機端會再次雙重確認價格與狀態。
- **完整 Discord 卡片**：顯示商品大圖、標題、日幣價格、即時換算台幣、商品狀態、命中規則名稱與直達連結。
- **智慧去重不洗版**：首次啟用新規則時可設定只先發幾筆測試（`initial_notify_limit`），其餘自動記錄在 `state/seen_items.json` 中，之後有真正新上架才通知。

---

## 一、如何編輯監控規則（`config.yaml`）

打開 `config.yaml`，在 `searches:` 下新增或修改項目：

```yaml
searches:
  # 方式 A：關鍵字 + 價格區間
  - name: "ちいかわ 娃娃 (¥1000~¥5000)"
    enabled: true
    keyword: "ちいかわ マスコット"
    price_min: 1000
    price_max: 5000
    only_on_sale: true
    exclude_keywords:
      - "確認用"
      - "専用"

  # 方式 B：直接貼煤爐搜尋網址（在煤爐網頁篩完分類/成色後複製網址即可）
  - name: "Switch 遊戲片"
    enabled: true
    url: "https://jp.mercari.com/search?keyword=Nintendo%20Switch&status=on_sale&price_min=2000&price_max=6000&item_condition_id=1,2,3"
    only_on_sale: true
```

---

## 二、本機測試指令（Windows PowerShell）

在專案資料夾執行：

```powershell
# 1. 不發 Discord 的實測（直接抓煤爐並印出結果與台幣換算）
.\.venv\Scripts\python.exe -m src.main --dry-run

# 2. 複製 .env.example 成 .env 並填入 DISCORD_WEBHOOK_URL 後，測試推播連線
.\.venv\Scripts\python.exe -m src.main --test-webhook

# 3. 實際執行一次（會推播到 Discord 並更新 state/seen_items.json）
.\.venv\Scripts\python.exe -m src.main
```

---

## 三、部署到 GitHub Actions（免開電腦 24H 自動跑）

### 步驟 1：建立 Discord Webhook
1. 打開你的 Discord 伺服器，選擇要收通知的文字頻道，點旁邊的 **齒輪（編輯頻道）**。
2. 左側選 **整合** → **Webhook** → **新 Webhook**。
3. 取個名字（例如「煤爐監控」），點 **複製 Webhook 網址**。

### 步驟 2：建立 GitHub 儲存庫並上傳檔案
1. 登入 [GitHub](https://github.com/)，右上角點 `+` → **New repository**。
2. 若希望 **每 5～10 分鐘高頻率跑且完全免費無限額度**，建議選 **Public（公開）**（你的 `DISCORD_WEBHOOK_URL` 放在 GitHub Secrets 裡是完全保密的，外人看不到）；如果不想公開關鍵字而選 **Private（私人）**，請參考下方免費額度提醒。點 **Create repository**。
3. 將本專案檔案（不含 `.venv` 與 `.env`）上傳至儲存庫（可使用 GitHub 網頁上傳、GitHub Desktop 或 Git）。

### 步驟 3：填入 Webhook 密鑰（Secret）
1. 在你的 GitHub 儲存庫頁面，點上方 **Settings** → 左側 **Secrets and variables** → **Actions**。
2. 點 **New repository secret**：
   - **Name**：`DISCORD_WEBHOOK_URL`
   - **Secret**：貼上步驟 1 複製的 Discord Webhook 網址
3. 點 **Add secret**。

### 步驟 4：手動測試一次
1. 點上方 **Actions** 分頁 → 左側點 **Mercari JP Discord Watcher**。
2. 點右側 **Run workflow** → **Run workflow** 立即執行。
3. 等約 20～30 秒變綠勾，看看你的 Discord 頻道有沒有跳出商品卡片！
4. 之後就會照 `.github/workflows/watch.yml` 的排程每 10 分鐘自動執行一次（且會自動存檔去重紀錄）。

> **免費額度重要提醒**：GitHub Actions 每次執行不足 1 分鐘會以 **1 分鐘**計費：
> - **Public（公開）儲存庫**：GitHub Actions **完全免費、不限分鐘數**（每 5 或 10 分鐘跑都沒問題；Discord Webhook 放在 Secrets 裡不會外洩）。
> - **Private（私人）儲存庫**：免費帳號每月有 **2,000 分鐘**額度。如果你希望儲存庫保持私人，建議把 `.github/workflows/watch.yml` 的排程改為 `*/30 * * * *`（每 30 分鐘一次，每月約 1,440 分鐘，安全在免費額度內）。
