// 追劇雷達設定：部署 Cloudflare 中繼站後，把它的網址填在 proxy（例如 "https://streaming-radar.你的名稱.workers.dev"）。
// 填了之後，使用者打開 App 就能直接用，不必自己申請 TMDB 金鑰。留空則每位使用者要自己輸入金鑰。
window.RADAR_CONFIG = {
  proxy: "https://streaming-radar.brianlan0822.workers.dev"
};
