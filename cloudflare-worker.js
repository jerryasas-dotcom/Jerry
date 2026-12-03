/**
 * 沖浪 即時報價代理（Cloudflare Worker，免費方案即可）
 * 作用：GitHub Pages 的網頁不能直接向證交所 MIS 要資料（瀏覽器的跨網域限制），
 *       這個 Worker 代為抓取並加上 CORS 標頭。只轉送 getStockInfo，不能拿來連其他網站。
 *
 * 用法：?codes=2330,3037,2886  → 回傳 {msgArray:[...]}（含加權 t00、櫃買 o00）
 */
const ALLOW_ORIGIN = "https://jerryasas-dotcom.github.io";   // 只允許你的網站使用（要開放給任何網站就改成 "*"）
const MIS = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp";

export default {
  async fetch(request) {
    const cors = {
      "Access-Control-Allow-Origin": ALLOW_ORIGIN,
      "Access-Control-Allow-Methods": "GET, OPTIONS",
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
    };
    if (request.method === "OPTIONS") return new Response(null, { headers: cors });

    const url = new URL(request.url);
    const codes = (url.searchParams.get("codes") || "")
      .split(",").filter(c => /^\d{4,6}[A-Z]?$/.test(c)).slice(0, 120);
    const keys = ["tse_t00.tw", "otc_o00.tw"];
    for (const c of codes) keys.push(`tse_${c}.tw`, `otc_${c}.tw`);  // 上市、上櫃都查，不存在的會自動略過

    const headers = {
      "User-Agent": "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Chrome/120 Safari/537.36",
      "Referer": "https://mis.twse.com.tw/stock/index.jsp",
    };
    const msgArray = [];
    const errors = [];
    for (let i = 0; i < keys.length; i += 50) {
      const q = `${MIS}?ex_ch=${encodeURIComponent(keys.slice(i, i + 50).join("|"))}&json=1&delay=0&_=${Date.now()}`;
      try {
        const r = await fetch(q, { headers });
        const js = await r.json();
        msgArray.push(...(js.msgArray || []));
      } catch (e) {
        errors.push(String(e));
      }
    }
    // 同一代號上市、上櫃只保留有資料的那筆
    const seen = new Set();
    const out = msgArray.filter(m => (seen.has(m.c) ? false : (seen.add(m.c), true)));
    return new Response(JSON.stringify({ msgArray: out, errors, time: new Date().toISOString() }), { headers: cors });
  },
};
