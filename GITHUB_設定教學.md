# 把沖浪放上 GitHub，用手機隨時看

完成後會得到一個公開網址，例如 `https://你的帳號.github.io/chonglang/`。手機不管用 Wi-Fi 還是 4G 都能打開，電腦也不用開著。

**整體架構**

| 部分 | 做什麼 | 費用 |
|---|---|---|
| GitHub Pages | 放網站（`docs/` 資料夾） | 免費 |
| GitHub Actions | 每個交易日 15:40、21:40 自動選股，更新網站名單 | 公開 repo 免費 |
| Cloudflare Worker（選用） | 轉送證交所即時報價，讓網頁顯示現價和觸發狀態 | 免費方案每天 10 萬次請求 |

**需要準備：** 一個 GitHub 帳號（https://github.com/signup），約 10 分鐘。

---

## 第一步：上傳到 GitHub

### 方法 A：終端機一鍵完成（推薦）

```bash
brew install gh                # 已經裝過可以跳過；沒有 Homebrew 請用方法 B
cd ~/Desktop/沖浪
bash publish_github.sh
```

- 第一次執行會開瀏覽器，請你登入 GitHub 並授權。登入由你自己完成，程式不會看到你的密碼。
- 腳本會自動完成三件事：建立公開的 repo `chonglang`、上傳檔案、開啟 GitHub Pages。
- 最後會印出網站網址。
- 之後在本機修改了程式，再執行一次 `bash publish_github.sh` 就會同步到 GitHub。

### 方法 B：用網頁上傳

1. 到 https://github.com/new 建立 repo。
   - 名稱填 `chonglang`
   - 選 **Public**
   - 按 Create repository
2. 在新 repo 頁面按 **uploading an existing file**，把 `沖浪` 資料夾裡的這些檔案和資料夾拖進去，然後按 Commit changes：
   - `docs/`、`daytrade_screener.py`、`export_web.py`、`dashboard.py`、`dashboard.html`
   - `README.md`、`.gitignore`、`cloudflare-worker.js`
   - **不要**上傳 `data/cache/`、`output/` 和 `data/.dashboard_key`
3. 自動選股的設定檔是隱藏資料夾，拖曳時常常會漏掉，所以要另外手動建立：
   1. 按 **Add file → Create new file**。
   2. 檔名欄輸入 `.github/workflows/screener.yml`。
   3. 用文字編輯器打開本機的 `沖浪/.github/workflows/screener.yml`，全部複製貼上，再按 Commit。
   4. 在 Finder 按 `Cmd + Shift + .` 可以顯示隱藏檔。
4. 開啟 Pages：到 **Settings → Pages**，Source 選 **Deploy from a branch**，Branch 選 `main`、資料夾選 `/docs`，按 Save。
5. 等 1～2 分鐘，網址是 `https://你的帳號.github.io/chonglang/`。

---

## 第二步：確認自動選股會動

1. 到 repo 的 **Actions** 頁面。第一次可能要按 **I understand… enable them** 啟用。
2. 左邊點「每日選股」，右邊按 **Run workflow** 手動跑一次，大約 3～5 分鐘。
3. 出現綠色勾勾就代表成功：`docs/data/latest.json` 會更新，網站名單也跟著更新。
4. 之後每個交易日的 15:40 和 21:40（台北時間）會自動執行。GitHub 的排程常會延遲 5～30 分鐘，這是正常的。

**如果出現紅色叉叉：**

GitHub 的主機在國外，證交所有時候會擋國外連線。這時可以改在自己的 Mac 上跑，再推上去：

```bash
cd ~/Desktop/沖浪
python3 daytrade_screener.py
bash publish_github.sh
```

也可以把錯誤訊息貼給 Claude 看。

---

## 第三步（選用）：開啟即時報價

網頁放在 GitHub 上，瀏覽器會擋掉跨網站的請求，不能直接向證交所要報價，所以需要一個小小的轉送站。

1. 到 https://dash.cloudflare.com/sign-up 註冊免費帳號。
2. 左側選單 **Workers & Pages → Create → Create Worker**，名稱填 `chonglang-quotes`，按 **Deploy**。
3. 按 **Edit code**，刪掉原本的內容。
4. 打開本機的 `沖浪/cloudflare-worker.js`，全部複製貼上，按 **Deploy**。
5. 複製 Worker 網址，例如 `https://chonglang-quotes.你的名稱.workers.dev`。
6. 在瀏覽器打開 `那個網址/?codes=2330`。看到一串 JSON，就代表成功。
7. 回到 GitHub repo，打開 `docs/config.js`，按鉛筆圖示編輯，把網址填進去，按 Commit：
   ```js
   QUOTE_PROXY: "https://chonglang-quotes.你的名稱.workers.dev"
   ```
8. 1～2 分鐘後重新整理網站，就會顯示現價、觸發狀態和價位條。

**建議：** 把 `cloudflare-worker.js` 第一行的 `ALLOW_ORIGIN` 改成你的網站，例如 `"https://你的帳號.github.io"`。這樣別人就不能拿你的 Worker 去抓資料。

---

## 第四步：加到手機主畫面

- **iPhone：** 用 Safari 打開網址 → 分享 → **加入主畫面**
- **Android：** 用 Chrome 打開網址 → 選單 → **加到主畫面**

之後點圖示就會像 App 一樣全螢幕開啟。網頁只在盤中 08:30～13:35 自動更新報價，其他時間會顯示最後一筆資料。

---

## 常見問題

**別人看得到嗎？**

repo 和網站都是公開的，知道網址的人就看得到選股名單和點位。但這些內容全部來自證交所的公開資料，沒有你的個人資訊。`.gitignore` 已經排除了存取金鑰和快取檔。

**網站和本機儀表板有什麼差別？**

兩邊畫面一樣，只差在：網站版沒有「重新選股」按鈕，選股改由 GitHub Actions 自動執行；即時報價則改走 Cloudflare Worker。

**名單多久更新一次？**

每個交易日 15:40 和 21:40 各一次。21:40 那次會補上融資融券和借券資料。也可以隨時到 Actions 頁面手動按 Run workflow。

**Actions 停止自動執行了？**

GitHub 會暫停 60 天沒有活動的公開 repo 的排程。到 Actions 頁面按 Enable 就會恢復。

> 僅供研究參考，不構成投資建議。
