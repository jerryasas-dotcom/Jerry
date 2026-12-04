/*
 * 沖浪 即時報價代理（Cloudflare Worker，免費方案即可）
 * GitHub Pages 的網頁不能直接向證交所、期交所、Yahoo 要資料（瀏覽器跨網域限制），
 * 這個 Worker 代為抓取並加上 CORS 標頭。只轉送下列三種查詢：
 *   ?codes=2330,3037            → 證交所 MIS 即時報價（含加權 t00、櫃買 o00）
 *   ?yahoo=^IXIC,^SOX&range=1d&interval=5m → Yahoo 走勢／K線（美股指數、期貨、台積電ADR、加權）
 *   ?taifex=1                   → 台指期近一（日盤＋夜盤，Yahoo 奇摩）
 */
const A = "https://jerryasas-dotcom.github.io";
const M = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp";
const Y = "https://query1.finance.yahoo.com/v8/finance/chart/";
const YT = "https://tw.stock.yahoo.com/_td-stock/api/resource/FinanceChartService.ApacLibraCharts;symbols=%5B%22WTX%26%22%5D;type=tick";
const UA = "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 Chrome/120 Safari/537.36";
async function mis(u) {
  const cs = (u.searchParams.get("codes") || "").split(",").filter(c => /^\d{4,6}[A-Z]?$/.test(c)).slice(0, 120);
  const k = ["tse_t00.tw", "otc_o00.tw"];
  for (const c of cs) k.push("tse_" + c + ".tw", "otc_" + c + ".tw");
  const H = { "User-Agent": UA, "Referer": "https://mis.twse.com.tw/stock/index.jsp" };
  const a = [], e = [];
  for (let i = 0; i < k.length; i += 50) {
    try {
      const r = await fetch(M + "?ex_ch=" + encodeURIComponent(k.slice(i, i + 50).join("|")) + "&json=1&delay=0&_=" + Date.now(), { headers: H });
      const j = await r.json();
      a.push(...(j.msgArray || []));
    } catch (x) { e.push(String(x)); }
  }
  const s = new Set();
  return { msgArray: a.filter(m => m.c && (s.has(m.c) ? false : (s.add(m.c), true))), errors: e, time: new Date().toISOString() };
}
async function yahoo(u) {
  const syms = (u.searchParams.get("yahoo") || "").split(",").filter(x => /^[\^A-Z0-9=.\-]{1,12}$/.test(x)).slice(0, 12);
  const rg = u.searchParams.get("range"), iv = u.searchParams.get("interval");
  const range = /^(1d|5d|1mo|3mo|6mo|1y|2y)$/.test(rg) ? rg : "1d";
  const itv = /^(1m|2m|5m|15m|30m|60m|1d|1wk)$/.test(iv) ? iv : "5m";
  const out = {};
  await Promise.all(syms.map(async s => {
    try {
      const r = await fetch(Y + encodeURIComponent(s) + "?range=" + range + "&interval=" + itv, { headers: { "User-Agent": UA } });
      const j = await r.json();
      const x = j.chart.result[0], q = (x.indicators.quote || [])[0] || {}, m = x.meta;
      out[s] = { p: m.regularMarketPrice, pc: m.chartPreviousClose, prev: m.previousClose, hi: m.regularMarketDayHigh, lo: m.regularMarketDayLow, t: m.regularMarketTime, g: m.gmtoffset, ts: x.timestamp || [], o: q.open || [], h: q.high || [], l: q.low || [], c: q.close || [], v: q.volume || [] };
    } catch (x) { out[s] = { err: String(x) }; }
  }));
  return out;
}
async function taifex() {
  // 期交所 API 會擋 Cloudflare 的連線（520），改用 Yahoo 奇摩「台指期近一」WTX&（含日盤與夜盤、1 分鐘走勢）
  try {
    const r = await fetch(YT, { headers: { "User-Agent": UA } });
    const x = (await r.json())[0].chart, m = x.meta, qt = x.quote || {}, q = (x.indicators.quote || [])[0] || {};
    const hr = new Date((m.regularMarketTime + 28800) * 1000).getUTCHours();
    const last = m.regularMarketPrice, ref = m.chartPreviousClose, diff = last - ref;
    return [{ s: hr >= 15 || hr < 8 ? "1" : "0", id: "WTX&", n: m.name, last, ref, diff, rate: diff / ref * 100, hi: +qt.dayHighPrice, lo: +qt.dayLowPrice, open: +qt.openPrice, t: m.regularMarketTime, vol: +qt.volume, g: m.gmtoffset, ts: x.timestamp || [], c: q.close || [] }];
  } catch (e) { return [{ s: "0", err: String(e) }]; }
}
export default {
  async fetch(q) {
    const h = { "Access-Control-Allow-Origin": A, "Access-Control-Allow-Methods": "GET, OPTIONS", "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" };
    if (q.method === "OPTIONS") return new Response(null, { headers: h });
    const u = new URL(q.url);
    let d;
    if (u.searchParams.has("yahoo")) d = await yahoo(u);
    else if (u.searchParams.has("taifex")) d = await taifex();
    else d = await mis(u);
    return new Response(JSON.stringify(d), { headers: h });
  },
};
