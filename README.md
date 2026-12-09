# 追劇雷達：手機 App 版（PWA）

這是一個可以「加入主畫面」的網頁 App。iPhone 和 Android 都能用，打開時是全螢幕，就像一般 App。

## 功能
- **官方榜**：各平台自己公布的排行榜，每天自動收集兩次。
  - Netflix：官方台灣每週 Top 10，分電影、影集。
  - myVideo：本日電影、戲劇、動漫、兒童、節目榜。
  - friDay影音：最多人觀看、電影熱播、韓劇、日劇等 8 個榜。
  - Hami Video：本週人氣、本月最熱門、戲劇、動漫、單次付費電影榜。
- **熱度榜**：其他平台（Disney+、愛奇藝等）依 TMDB 每日熱度排序，不是平台官方排名。
- **新上架**：本日或本月上架的作品，平台可複選。
- **類型**：依類型瀏覽，可再篩選平台。
- **搜尋**：輸入片名，就會列出在哪些平台可以訂閱、免費、租借或購買觀看。

## 免費部署到 GitHub Pages（約 10 分鐘）

1. 註冊或登入 [GitHub](https://github.com)，按右上角「+ → New repository」，名稱填 `streaming-radar`，設為 **Public**，按 Create。
2. 在新的 repository 頁面按「uploading an existing file」，把這個資料夾裡**所有檔案和資料夾**拖進去，再按「Commit changes」。
   - `.github` 是隱藏資料夾，在 Mac 上按 `Cmd + Shift + .` 才會顯示。要是一直上傳不了，可以在網頁上用「Add file → Create new file」，檔名輸入 `.github/workflows/update-charts.yml`，再把檔案內容貼上。
3. 開啟網站：到 **Settings → Pages**，Source 選「Deploy from a branch」，Branch 選 `main` 和 `/ (root)`，按 Save。大約 1 分鐘後，網址會是 `https://你的帳號.github.io/streaming-radar/`。
4. 讓榜單自動更新：
   - 到 **Settings → Actions → General**，最下方的「Workflow permissions」選「Read and write permissions」，按 Save。
   - 再到 **Actions** 分頁，選「更新各平台榜單」，按「Run workflow」先執行一次。之後每天台灣時間 09:17 和 21:17 會自動執行。
5. 用手機打開這個網址：
   - **iPhone**：用 Safari 打開，點「分享」，選「加入主畫面」。
   - **Android**：用 Chrome 打開，點畫面上的「安裝」，或從選單選「安裝應用程式」。
6. 第一次開啟時，貼上你的 TMDB API 金鑰。金鑰可以在 https://www.themoviedb.org/settings/api 免費申請。

## 第一次執行後要檢查
到 Actions 點開剛才那次執行，展開「收集榜單」步驟，看每個平台的結果：
- `✓ myVideo: 電影榜 10、戲劇榜 10…` 表示成功。
- `✗ hami: 頁面上找不到榜單內容…` 表示這個網站的頁面結構和預期不同。把這段訊息貼給 Claude，就能依實際頁面調整程式。

**某個平台抓取失敗時**，App 會繼續顯示上次成功的榜單，並在該平台旁標示 ⚠，其他平台不受影響。

## 檔案說明
| 檔案 | 用途 |
|---|---|
| `index.html` | App 本體 |
| `manifest.webmanifest`、`icons/` | App 名稱和圖示，讓 App 可以安裝 |
| `sw.js` | 離線快取：沒有網路時，也能看上次載入的內容 |
| `scripts/update_charts.py` | 讀取四個平台的公開榜單，整理成資料檔 |
| `data/charts.json` | 最新的榜單，App 讀這個檔案 |
| `data/history/日期.json` | 每天的榜單紀錄，之後可以用來做走勢、累積積分 |
| `.github/workflows/update-charts.yml` | 每天自動執行收集程式兩次 |

## 收集原則
- 每個網頁每次只讀一次，一天兩次。
- 只讀 robots.txt 沒有禁止的頁面。
- 在 App 裡標明來源並附連結。

如果 App 要公開推廣或商業化，請先閱讀各平台的使用條款；必要時聯繫平台取得授權。

## 之後可以加的功能
- **加入其他平台**：在 `update_charts.py` 裡照現有寫法加一個函式。
- **需要瀏覽器才能顯示榜單的網站**（例如愛奇藝國際版）：在 `requirements.txt` 加上 `playwright`，並在 workflow 裡加一行 `playwright install --with-deps chromium`。程式在一般讀取找不到榜單時，會自動改用瀏覽器載入。
- **累積積分**：用 `data/history/` 的每日紀錄，照 FlixPatrol 的方式計分（第 1 名 10 分到第 10 名 1 分），做出週榜和月榜。
