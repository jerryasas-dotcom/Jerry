#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
回測：用「前一交易日收盤」跑出的候選名單與點位，對照「當天」實際 5 分鐘走勢，
檢查突破／跌破有沒有觸發、先碰目標還是先碰停損，以及盤前情境（夜盤＋美股）是否猜對開盤方向。

  python3 backtest.py --days 3        # 回測最近 3 個交易日
結果寫到 docs/backtest.md 與 docs/data/backtest.json（網站與 GitHub 上都看得到）。

交易規則（與網站點位一致）：
  多方：盤中價格 ≥ 突破進場 才進場（開盤就跳空在進場價之上，以開盤價成交）。
        之後先碰 突破停損 → 停損；先碰 目標1 → 一半出場、剩下停損移到進場價，續抱看 目標2；
        13:25 前都沒碰到 → 以最後一根 K 棒收盤價出場。
  空方：鏡像（跌破放空進場、空單停損、目標1/目標2）。
  同一根 5 分 K 同時碰到停損與目標時，保守假設先停損。
  成本：手續費 0.1425%×2×6 折 + 當沖證交稅 0.15% ≈ 0.32%。
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import math
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd
import requests

HERE = Path(__file__).resolve().parent
OUT = HERE / "output"
DOCS = HERE / "docs"
TZ = dt.timezone(dt.timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120 Safari/537.36"}
COST = 0.1425 * 2 * 0.6 + 0.15  # %
TECH = {"半導體業", "電子零組件業", "電腦及週邊設備業", "光電業", "通信網路業", "其他電子業", "電子通路業", "資訊服務業", "數位雲端"}


def _proxy() -> str:
    try:
        import re
        m = re.search(r'^\s*QUOTE_PROXY:\s*"([^"]*)"', (DOCS / "config.js").read_text(encoding="utf-8"), re.M)
        return m.group(1).rstrip("/") if m and m.group(1) else "https://chonglang-quotes.jerryasas.workers.dev"
    except Exception:
        return ""


PROXY = _proxy()
_CACHE: dict = {}


def yahoo_many(syms: list[str], rng: str, itv: str) -> dict:
    """經由自己的 Cloudflare Worker 抓 Yahoo（GitHub 主機直接連 Yahoo 會被擋）。回傳 {sym: {...}}"""
    out, need = {}, []
    for s_ in syms:
        k = (s_, rng, itv)
        if k in _CACHE:
            out[s_] = _CACHE[k]
        else:
            need.append(s_)
    for i in range(0, len(need), 12):
        batch = need[i:i + 12]
        for t in range(3):
            try:
                if PROXY:
                    r = requests.get(PROXY + "/", params={"yahoo": ",".join(batch), "range": rng, "interval": itv},
                                     headers=UA, timeout=30)
                    d = r.json()
                else:
                    d = {}
                    for s_ in batch:
                        rr = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{s_}",
                                          params={"range": rng, "interval": itv}, headers=UA, timeout=20).json()
                        x = rr["chart"]["result"][0]; q = x["indicators"]["quote"][0]
                        d[s_] = {"g": x["meta"].get("gmtoffset", 0), "ts": x.get("timestamp") or [],
                                 "o": q["open"], "h": q["high"], "l": q["low"], "c": q["close"]}
                break
            except Exception as e:
                print("Yahoo 抓取失敗，重試：", batch[:3], e)
                d = {}
                time.sleep(2 * (t + 1))
        for s_ in batch:
            v = d.get(s_) or {}
            _CACHE[(s_, rng, itv)] = v
            out[s_] = v
        time.sleep(0.5)
    return out


def _frame(x: dict) -> pd.DataFrame:
    if not x or not x.get("ts"):
        return pd.DataFrame(columns=["t", "o", "h", "l", "c", "date", "hm"])
    df = pd.DataFrame({"t": x["ts"], "o": x["o"], "h": x["h"], "l": x["l"], "c": x["c"],
                       "v": x.get("v") or [0] * len(x["ts"])})
    df = df.dropna(subset=["o", "h", "l", "c"])
    df["v"] = df["v"].fillna(0)
    g = x.get("g") or 0
    loc = [dt.datetime.fromtimestamp(t + g, dt.timezone.utc) for t in df["t"]]
    df["date"] = [d.strftime("%Y%m%d") for d in loc]
    df["hm"] = [dt.datetime.fromtimestamp(t, TZ).strftime("%H:%M") for t in df["t"]]
    return df


def daily(sym: str, rng: str = "3mo") -> pd.DataFrame:
    x = dict(yahoo_many([sym], rng, "1d").get(sym) or {})
    if x.get("c") and x["c"][-1] is None and x.get("p"):  # 最後一根日 K 還沒定案時用最新價補
        for k in ("o", "h", "l", "c"):
            x[k] = list(x[k]); x[k][-1] = x[k][-1] if x[k][-1] is not None else x["p"]
    df = _frame(x)
    return df.drop_duplicates("date", keep="last").reset_index(drop=True)


def twii_twse(months: int = 3) -> pd.DataFrame:
    """加權指數日線（證交所 MI_5MINS_HIST，官方資料）"""
    rows, today = [], dt.datetime.now(TZ).date()
    for k in range(months - 1, -1, -1):
        y, m = today.year, today.month - k
        while m <= 0:
            y, m = y - 1, m + 12
        try:
            r = requests.get("https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST",
                             params={"date": f"{y}{m:02d}01", "response": "json"}, headers=UA, timeout=30)
            for d_, o_, h_, l_, c_ in (r.json().get("data") or []):
                yy, mm, dd = d_.strip().split("/")
                f_ = lambda v: float(str(v).replace(",", ""))
                rows.append({"date": f"{int(yy) + 1911}{int(mm):02d}{int(dd):02d}", "o": f_(o_), "h": f_(h_), "l": f_(l_), "c": f_(c_)})
        except Exception as e:
            print("證交所加權指數抓取失敗：", y, m, e)
        time.sleep(1)
    return pd.DataFrame(rows).drop_duplicates("date").sort_values("date").reset_index(drop=True) if rows else pd.DataFrame()


INTRA_RANGE = "5d"


def intraday(sym: str, date: str) -> pd.DataFrame:
    df = _frame(yahoo_many([sym], INTRA_RANGE, "5m").get(sym))
    if df.empty:
        return df
    df["date"] = [dt.datetime.fromtimestamp(t, TZ).strftime("%Y%m%d") for t in df["t"]]
    df = df[(df["date"] == date) & (df["hm"] >= "09:00") & (df["hm"] <= "13:25")]
    return df.reset_index(drop=True)


def simulate(bars: pd.DataFrame, side: str, entry: float, stop: float, t1: float, t2: float,
             allow=None, mexit=None) -> dict:
    """回傳 {result, fill, exit_pnl%, time, hit_t1, hit_t2, mfe%, mae%}
    allow(hm)：該時間點大盤條件是否允許進場；mexit(hm)：持有中大盤轉向就出場（都只用該時間之前已完成的 K 棒）"""
    if bars.empty:
        return {"result": "無資料"}
    sgn = 1 if side == "long" else -1
    fill = None
    blocked = False
    for i, b in bars.iterrows():
        trig = b["h"] >= entry if side == "long" else b["l"] <= entry
        if not trig:
            continue
        if allow is not None and not allow(b["hm"]):
            blocked = True
            continue
        gap = (b["o"] > entry) if side == "long" else (b["o"] < entry)
        fill = b["o"] if gap else entry
        t_in, i_in = b["hm"], i
        break
    if fill is None and blocked:
        return {"result": "大盤不配合不進場"}
    if fill is None:
        hi, lo = bars["h"].max(), bars["l"].min()
        near = (entry - hi) / entry * 100 if side == "long" else (lo - entry) / entry * 100
        return {"result": "未觸發", "near%": round(float(near), 2)}

    if (side == "long" and fill >= t1) or (side == "short" and fill <= t1):
        return {"result": "跳空過目標1不追", "gap%": round(float((fill / entry - 1) * 100 * sgn), 2)}
    rest = bars.iloc[i_in:]
    half_done, stop_now, pnl_parts, res = False, stop, [], None
    best = worst = fill
    t_out = None
    for j, (_, b) in enumerate(rest.iterrows()):
        if j > 0 and mexit is not None and mexit(b["hm"]):  # 大盤翻到開盤價另一邊 → 這根 K 棒開盤出場
            pnl_parts.append((0.5 if half_done else 1.0, b["o"]))
            res = "大盤轉向出場"; t_out = b["hm"]
            worst = min(worst, b["o"]) if side == "long" else max(worst, b["o"])
            break
        first = j == 0 and fill == entry  # 進場那根 K 棒：低點可能發生在突破之前，用收盤判斷是否真的跌回停損
        lo_, hi_ = (b["c"] if first and side == "long" else b["l"]), (b["c"] if first and side == "short" else b["h"])
        best = max(best, b["h"]) if side == "long" else min(best, b["l"])
        worst = min(worst, lo_) if side == "long" else max(worst, hi_)
        hit_stop = lo_ <= stop_now if side == "long" else hi_ >= stop_now
        hit_t1 = b["h"] >= t1 if side == "long" else b["l"] <= t1
        hit_t2 = b["h"] >= t2 if side == "long" else b["l"] <= t2
        if hit_stop:  # 同根 K 棒保守先算停損
            px = stop_now
            if not half_done:
                pnl_parts = [(1.0, px)]
                res = "停損"
            else:
                pnl_parts.append((0.5, px))
                res = "目標1後保本出場"
            t_out = b["hm"]
            break
        if not half_done and hit_t1:
            half_done = True
            pnl_parts.append((0.5, t1))
            stop_now = fill
            if hit_t2:
                pnl_parts.append((0.5, t2)); res = "目標2"; t_out = b["hm"]; break
            continue
        if half_done and hit_t2:
            pnl_parts.append((0.5, t2)); res = "目標2"; t_out = b["hm"]; break
    if res is None:
        last = rest.iloc[-1]["c"]
        pnl_parts.append((0.5 if half_done else 1.0, last))
        res = "目標1＋收盤出場" if half_done else "收盤出場"
        t_out = "13:25"
    pnl = sum(w * (px / fill - 1) * 100 * sgn for w, px in pnl_parts)
    return {"result": res, "fill": round(float(fill), 2), "in": t_in, "out": t_out,
            "pnl%": round(float(pnl), 2), "net%": round(float(pnl) - COST, 2),
            "mfe%": round((best / fill - 1) * 100 * sgn, 2), "mae%": round((worst / fill - 1) * 100 * sgn, 2)}


def tick(p: float) -> float:
    return 0.01 if p < 10 else 0.05 if p < 50 else 0.1 if p < 100 else 0.5 if p < 500 else 1 if p < 1000 else 5


RULES = {"open": "原規則（09:00 起突破就進場）", "0915": "09:15 後才進場",
         "orb": "09:15 後＋突破開盤 15 分鐘高點（空：跌破低點）",
         "0915_m": "09:15 後＋大盤濾網",
         "orb_m": "開盤區間突破＋大盤濾網",
         "orb_mx": "開盤區間突破＋大盤濾網＋大盤轉向出場",
         "0915_m_vw": "09:15 後＋大盤濾網＋個股站上均價線（VWAP）",
         "0915_m_op": "09:15 後＋大盤濾網＋個股守住自己的開盤價"}


def stock_fn(bars: pd.DataFrame, side: str, kind: str):
    """個股濾網（只用 hm 之前已完成的 K 棒）：vw＝收盤在當日 VWAP 之上（空：之下）；op＝收盤在當日開盤價之上（空：之下）"""
    if bars is None or bars.empty:
        return None
    hms = list(bars["hm"]); cs = list(bars["c"]); o0 = float(bars["o"].iloc[0])
    tp = ((bars["h"] + bars["l"] + bars["c"]) / 3).tolist(); vs = bars["v"].tolist() if "v" in bars else [0] * len(hms)

    def ok(hm):
        idx = [i for i, h in enumerate(hms) if h < hm]
        if not idx:
            return True
        last = cs[idx[-1]]
        if kind == "op":
            ref = o0
        else:
            vol = sum(vs[i] for i in idx)
            ref = sum(tp[i] * vs[i] for i in idx) / vol if vol > 0 else sum(tp[i] for i in idx) / len(idx)
        return last > ref if side == "long" else last < ref
    return ok


def market_fn(mb: pd.DataFrame, side: str):
    """大盤濾網：在 hm 這根 K 棒開始前，加權指數最後一根已完成 K 棒收盤 > 當日開盤（做多）／ < 開盤（做空）"""
    if mb is None or mb.empty:
        return None
    o0 = float(mb["o"].iloc[0]); hms = list(mb["hm"]); cs = list(mb["c"])

    def ok(hm):
        prev = [c for h, c in zip(hms, cs) if h < hm]
        if not prev:
            return True
        return prev[-1] > o0 if side == "long" else prev[-1] < o0
    return ok


def simulate_rule(bars: pd.DataFrame, side: str, entry: float, stop: float, t1: float, t2: float, rule: str,
                  mb: pd.DataFrame | None = None) -> dict:
    allow = mexit = None
    parts = rule.split("_"); rule, flags = parts[0], parts[1:]
    checks = []
    if "m" in flags or "mx" in flags:
        f = market_fn(mb, side)
        if f is not None:
            checks.append(f)
            if "mx" in flags:
                mexit = (lambda g: (lambda hm: not g(hm)))(f)
    for k in ("vw", "op"):
        if k in flags:
            f = stock_fn(bars, side, k)
            if f is not None:
                checks.append(f)
    if checks:
        allow = (lambda cs_: (lambda hm: all(c(hm) for c in cs_)))(checks)
    if rule == "open" or bars.empty:
        return simulate(bars, side, entry, stop, t1, t2, allow, mexit)
    pre, post = bars[bars["hm"] < "09:15"], bars[bars["hm"] >= "09:15"].reset_index(drop=True)
    e = entry
    if rule == "orb" and not pre.empty:
        if side == "long":
            ph = float(pre["h"].max()); e = max(entry, round(ph + tick(ph), 2))
        else:
            pl = float(pre["l"].min()); e = min(entry, round(pl - tick(pl), 2))
        # 進場價被墊高（壓低）到已經越過停損另一側時，原本的停損就不合理，視為不進場
        if (side == "long" and e <= stop) or (side == "short" and e >= stop):
            return {"result": "未觸發"}
    res = simulate(post, side, e, stop, t1, t2, allow, mexit)
    res["entry_used"] = e
    return res


def taifex_night(start: str, end: str) -> dict:
    """{交易日: 夜盤漲跌%}（期交所把 15:00 開始的夜盤歸到下一個交易日）"""
    try:
        r = requests.post("https://www.taifex.com.tw/cht/3/futDataDown", headers=UA, timeout=30, data={
            "down_type": "1", "commodity_id": "TX", "commodity_id2": "",
            "queryStartDate": f"{start[:4]}/{start[4:6]}/{start[6:]}", "queryEndDate": f"{end[:4]}/{end[4:6]}/{end[6:]}"})
        df = pd.read_csv(io.StringIO(r.content.decode("big5", errors="ignore")), index_col=False)
        df.columns = [c.strip() for c in df.columns]
        df = df[df["到期月份(週別)"].astype(str).str.strip().str.fullmatch(r"\d{6}")]
        df["交易日期"] = df["交易日期"].astype(str).str.replace("/", "")
        df["收盤價"] = pd.to_numeric(df["收盤價"], errors="coerce")
        out = {}
        dates = sorted(df["交易日期"].unique())
        for i, d in enumerate(dates):
            x = df[df["交易日期"] == d]
            near = x["到期月份(週別)"].astype(str).str.strip().min()
            night = x[(x["交易時段"].astype(str).str.strip() == "盤後") & (x["到期月份(週別)"].astype(str).str.strip() == near)]
            if night.empty or i == 0:
                continue
            p = df[(df["交易日期"] == dates[i - 1]) & (df["交易時段"].astype(str).str.strip() == "一般")
                   & (df["到期月份(週別)"].astype(str).str.strip() == near)]
            if p.empty:
                continue
            out[d] = round((night["收盤價"].iloc[0] / p["收盤價"].iloc[0] - 1) * 100, 2)
        return out
    except Exception as e:
        print("期交所夜盤資料抓取失敗：", e)
        return {}


def ret_before(df: pd.DataFrame, date: str) -> float | None:
    """美股：台股交易日 date 之前最後一個美股交易日的漲跌%"""
    x = df[df["date"] < date]
    if len(x) < 2:
        return None
    return round((x["c"].iloc[-1] / x["c"].iloc[-2] - 1) * 100, 2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--rule", default="0915", choices=list(RULES), help="明細與主要統計用的進場規則")
    a = ap.parse_args()

    global INTRA_RANGE
    INTRA_RANGE = "5d" if a.days <= 4 else "1mo"
    print("報價來源：", PROXY or "Yahoo 直連")
    tw = twii_twse()
    if tw.empty:
        tw = daily("^TWII")
    if tw.empty:
        raise SystemExit("抓不到加權指數日線，請確認 Cloudflare Worker 是否正常")
    today = dt.datetime.now(TZ).strftime("%Y%m%d")
    dates = [d for d in tw["date"] if d <= today]
    if dt.datetime.now(TZ).strftime("%H%M") < "1330" and dates and dates[-1] == today:
        dates = dates[:-1]  # 今天還沒收盤
    pairs = [(dates[i - 1], dates[i]) for i in range(len(dates) - a.days, len(dates))]
    print("回測日：", pairs)

    us = {s: daily(s) for s in ["^SOX", "TSM", "NQ=F", "^IXIC", "^GSPC", "^DJI"]}
    night = taifex_night(pairs[0][0], pairs[-1][1])

    days, trades = [], []
    for sig, d in pairs:
        if not (OUT / f"{sig}_多方候選_點位.csv").exists():
            print(f"== 用 {sig} 收盤資料重跑選股")
            subprocess.run([sys.executable, str(HERE / "daytrade_screener.py"), "--date", sig], check=False)
        def rd(p_):
            try:
                return pd.read_csv(p_, dtype={"代號": str}, encoding="utf-8-sig")
            except Exception:  # 當天沒有候選（空檔案）
                return pd.DataFrame(columns=["代號"])
        L = rd(OUT / f"{sig}_多方候選_點位.csv")
        S = rd(OUT / f"{sig}_空方候選_點位.csv")
        print(f"   {sig} → {d}：多方 {len(L)} 檔、空方 {len(S)} 檔")
        allp = OUT / f"{sig}_全部個股.csv"
        mkt = {}
        if allp.exists():
            A = pd.read_csv(allp, dtype={"code": str}, encoding="utf-8-sig")
            mkt = dict(zip(A["code"], A["market"]))

        # 盤前情境
        parts = {"台指期夜盤": night.get(d), "費城半導體": ret_before(us["^SOX"], d),
                 "台積電ADR": ret_before(us["TSM"], d), "那斯達克期貨": ret_before(us["NQ=F"], d)}
        w = {"台指期夜盤": 0.45, "費城半導體": 0.2, "台積電ADR": 0.2, "那斯達克期貨": 0.15}
        ok = {k: v for k, v in parts.items() if v is not None}
        bias = round(sum(v * w[k] for k, v in ok.items()) / sum(w[k] for k in ok), 2) if ok else None
        label = None if bias is None else ("偏多" if bias >= 0.5 else "偏空" if bias <= -0.5 else "中性")
        row = tw[tw["date"] == d].iloc[0]
        prev = tw[tw["date"] < d].iloc[-1]
        gap = round((row["o"] / prev["c"] - 1) * 100, 2)
        chg = round((row["c"] / prev["c"] - 1) * 100, 2)
        hit_open = None if label in (None, "中性") else ((gap > 0) == (label == "偏多"))
        hit_close = None if label in (None, "中性") else ((chg > 0) == (label == "偏多"))
        days.append({"signal": sig, "date": d, "parts": parts, "bias": bias, "label": label,
                     "twii_gap%": gap, "twii_chg%": chg, "hit_open": hit_open, "hit_close": hit_close,
                     "us": {s: ret_before(us[s], d) for s in ["^IXIC", "^GSPC", "^DJI"]}})

        syms = [c + (".TWO" if mkt.get(c) == "otc" else ".TW") for c in list(L["代號"]) + list(S["代號"])]
        yahoo_many(syms + ["^TWII"], INTRA_RANGE, "5m")  # 一次批次抓好
        mb = intraday("^TWII", d)
        print(f"   {d} 加權指數 5 分 K：{len(mb)} 根")
        for side, T, ecol, scol in [("long", L, "突破進場", "突破停損"), ("short", S, "跌破放空", "空單停損")]:
            for rank, r in enumerate(T.to_dict("records"), 1):
                code = r["代號"]
                sym = code + (".TWO" if mkt.get(code) == "otc" else ".TW")
                bars = intraday(sym, d)
                if bars.empty and sym.endswith(".TW"):
                    bars = intraday(code + ".TWO", d)
                if not bars.empty and abs(bars["o"].iloc[0] / r["收"] - 1) > 0.11:
                    res = {"result": "資料異常"}  # 開盤價超出漲跌幅，代表抓到的不是同一檔或資料有誤
                else:
                    res = simulate_rule(bars, side, r[ecol], r[scol], r["目標1"], r["目標2"], a.rule, mb)
                    res["v"] = {k: {kk: vv for kk, vv in simulate_rule(bars, side, r[ecol], r[scol], r["目標1"], r["目標2"], k, mb).items()
                                    if kk in ("result", "pnl%", "net%", "in")} for k in RULES}
                adj = 0
                if bias is not None:
                    pts = max(-3, min(3, bias * 1.5))
                    adj = round((1 if side == "long" else -1) * pts * (1 if r["產業"] in TECH else 0.5), 2)
                trades.append({"date": d, "side": side, "rank": rank, "code": code, "name": r["名稱"], "ind": r["產業"],
                               "score": r["評分"], "adj_score": round(r["評分"] + adj, 2), "entry": r[ecol], "stop": r[scol],
                               "t1": r["目標1"], "t2": r["目標2"], "type": r.get("放空類型", ""), **res})

    # ---- 統計
    T = pd.DataFrame(trades)

    def stats(x: pd.DataFrame) -> dict:
        n = len(x)
        trig = x[x["result"].isin(["停損", "目標1後保本出場", "目標2", "目標1＋收盤出場", "收盤出場", "大盤轉向出場"])]
        if not len(trig):
            return {"n": n, "trig": 0}
        win = trig["pnl%"] > 0
        t1 = trig["result"].isin(["目標1後保本出場", "目標2", "目標1＋收盤出場"])
        return {"n": n, "trig": len(trig), "trig_rate": round(len(trig) / n * 100, 1),
                "t1_rate": round(t1.mean() * 100, 1), "stop_rate": round((trig["result"] == "停損").mean() * 100, 1),
                "win_rate": round(win.mean() * 100, 1), "avg_pnl": round(trig["pnl%"].mean(), 2),
                "avg_net": round(trig["net%"].mean(), 2), "sum_net": round(trig["net%"].sum(), 2)}

    summary = {}
    for side in ["long", "short"]:
        X = T[T["side"] == side] if len(T) else pd.DataFrame(columns=["side", "rank", "date", "adj_score", "result"])
        summary[side] = {"all": stats(X), "top10": stats(X[X["rank"] <= 10]),
                         "top10_adj": stats(X.sort_values("adj_score", ascending=False).groupby("date").head(10)),
                         "by_day": {d: stats(X[X["date"] == d]) for d in X["date"].unique()}}

    payload = {"generated": dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M"), "cost%": round(COST, 3),
               "days": days, "summary": summary, "trades": trades}
    (DOCS / "data").mkdir(parents=True, exist_ok=True)
    (DOCS / "data" / "backtest.json").write_text(json.dumps(payload, ensure_ascii=False, default=lambda o: o.item() if hasattr(o, "item") else str(o)), encoding="utf-8")

    # ---- Markdown 報告
    md = [f"# 沖浪模型回測（最近 {a.days} 個交易日，主要規則：{RULES[a.rule]}）", "",
          f"產生時間 {payload['generated']}；成本以 {COST:.2f}% 計（手續費 6 折＋當沖稅）。", "",
          "## 盤前情境 vs 實際大盤", "",
          "| 交易日 | 夜盤 | 費半 | 台積ADR | NQ | 情境分數 | 判斷 | 加權開盤跳空 | 加權收盤 | 開盤吻合 | 收盤吻合 |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    f = lambda v: "—" if v is None else f"{v:+.2f}%"
    yn = lambda v: "—" if v is None else ("✅" if v else "❌")
    for x in days:
        p = x["parts"]
        md.append(f"| {x['date']} | {f(p['台指期夜盤'])} | {f(p['費城半導體'])} | {f(p['台積電ADR'])} | {f(p['那斯達克期貨'])} | "
                  f"{'—' if x['bias'] is None else x['bias']} | {x['label'] or '—'} | {f(x['twii_gap%'])} | {f(x['twii_chg%'])} | "
                  f"{yn(x['hit_open'])} | {yn(x['hit_close'])} |")
    TRIG = ["停損", "目標1後保本出場", "目標2", "目標1＋收盤出場", "收盤出場", "大盤轉向出場"]
    md += ["", "## 進場時間規則比較", "", f"明細與下方統計採用：**{RULES[a.rule]}**", "",
           "| 方向 | 規則 | 進場筆數 | 勝率 | 停損率 | 平均（扣成本） | 合計（扣成本） | 各日合計 |", "|---|---|---|---|---|---|---|---|"]
    comp = {}
    for side, nm in [("long", "多"), ("short", "空")]:
        for k, lab in RULES.items():
            rows_ = [(t["date"], t["v"][k]) for t in trades if t["side"] == side and "v" in t]
            got = [(d_, v) for d_, v in rows_ if v["result"] in TRIG]
            if not got:
                md.append(f"| {nm} | {lab} | 0 | — | — | — | — | — |"); continue
            n_ = len(got); net = [v["net%"] for _, v in got]
            win = sum(1 for _, v in got if v["pnl%"] > 0) / n_ * 100
            stp = sum(1 for _, v in got if v["result"] == "停損") / n_ * 100
            byd = {}
            for d_, v in got:
                byd[d_] = byd.get(d_, 0) + v["net%"]
            comp[f"{side}_{k}"] = {"n": n_, "win": round(win, 1), "stop": round(stp, 1), "avg_net": round(sum(net) / n_, 2),
                                   "sum_net": round(sum(net), 2), "by_day": {d_: round(x, 2) for d_, x in byd.items()}}
            md.append(f"| {nm} | {lab} | {n_} | {win:.0f}% | {stp:.0f}% | {sum(net) / n_:+.2f}% | {sum(net):+.2f}% | "
                      + "、".join(f"{d_[4:6]}/{d_[6:]} {x:+.1f}%" for d_, x in sorted(byd.items())) + " |")
    payload["compare"] = comp
    (DOCS / "data" / "backtest.json").write_text(json.dumps(payload, ensure_ascii=False, default=lambda o: o.item() if hasattr(o, "item") else str(o)), encoding="utf-8")
    for side, nm in [("long", "多方（突破進場）"), ("short", "空方（跌破放空）")]:
        s = summary[side]
        md += ["", f"## {nm}", "", "| 範圍 | 檔數 | 觸發 | 觸發率 | 先到目標1 | 停損 | 勝率 | 平均損益 | 扣成本 | 合計扣成本 |",
               "|---|---|---|---|---|---|---|---|---|---|"]
        for k, lab in [("all", "全部"), ("top10", "評分前10"), ("top10_adj", "情境調整後前10")] + [(d, d) for d in s["by_day"]]:
            v = s[k] if k in s else s["by_day"][k]
            if not v.get("trig"):
                md.append(f"| {lab} | {v['n']} | 0 | — | — | — | — | — | — | — |"); continue
            md.append(f"| {lab} | {v['n']} | {v['trig']} | {v['trig_rate']}% | {v['t1_rate']}% | {v['stop_rate']}% | {v['win_rate']}% | "
                      f"{v['avg_pnl']:+.2f}% | {v['avg_net']:+.2f}% | {v['sum_net']:+.2f}% |")
    md += ["", "## 明細（有觸發的單）", "", "| 日期 | 方向 | 名次 | 股票 | 進場 | 停損 | 目標1 | 成交 | 進/出 | 結果 | 損益 | 最大有利 | 最大不利 |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for t in trades:
        if t.get("fill") is None:
            continue
        md.append(f"| {t['date']} | {'多' if t['side']=='long' else '空'} | {t['rank']} | {t['code']} {t['name']} | {t['entry']} | {t['stop']} | {t['t1']} | "
                  f"{t['fill']} | {t['in']}/{t['out']} | {t['result']} | {t['pnl%']:+.2f}% | {t['mfe%']:+.2f}% | {t['mae%']:+.2f}% |")
    (DOCS / "backtest.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md[:40]))


if __name__ == "__main__":
    main()
