#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
台股當沖選股 + 進出場點位產生器（上市 TWSE）
================================================
每天收盤後執行，產出「下一個交易日」的：
  1. 產業漲幅排行（當日 / 5 日，成交值加權）
  2. 多方候選、空方候選（量能、波動、趨勢、籌碼篩選 + 評分）
  3. 每檔的樞紐點位、漲跌停價、進場 / 停損 / 目標價
  4. 籌碼面：外資 / 投信連買(賣)天數、融資融券增減、借券賣出、千張大戶持股

資料來源（皆為公開資料）：
  臺灣證券交易所  MI_INDEX 行情 / 產業、TWTB4U 當沖標的、T86 三大法人、
                  MI_MARGN 融資融券、TWT93U 借券賣出
  集保結算所      股權分散表（每週）

用法：
  pip3 install requests pandas tabulate
  python3 daytrade_screener.py                  # 自動抓最近交易日
  python3 daytrade_screener.py --date 20261203  # 指定資料日
  python3 dashboard.py                          # 開啟儀表板看結果與即時報價

建議時間：
  15:30 後可跑（三大法人已公布）；21:30 後再跑一次可補上當天融資券與借券資料。

注意：本程式僅為研究與輔助工具，非投資建議。
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import math
import re
import time
from pathlib import Path

import pandas as pd

try:
    import requests
except ImportError:  # 讓純計算函式在沒有 requests 的環境也能測試
    requests = None

BASE = "https://www.twse.com.tw/rwd/zh"
TDCC_URL = "https://opendata.tdcc.com.tw/getOD.ashx?id=1-5"
TPEX_URL = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"
BROKER_URL = "https://fubon-ebrokerdj.fbs.com.tw/z/zg/zgb/zgb0.djhtm"  # 券商分點進出排行（公開網頁）
DEFAULT_DAYTRADE_BROKERS = [  # 名稱, 總公司代號 a, 分點代號 b, 類別（市場俗稱，非官方名單）
    ("凱基-台北", "9200", "9268", "主要"), ("凱基-松山", "9200", "9217", "主要"),
    ("元大-土城永寧", "9800", "9875", "主要"), ("國票-敦北法人", "7790", "0037003700390063", "主要"),
    ("富邦-建國", "9600", "9658", "主要"), ("群益金鼎-大安", "9100", "0039003100380065", "主要"),
    ("美林", "1440", "1440", "外資"), ("摩根大通", "8440", "8440", "外資"),
    ("凱基-嘉義", "9200", "9252", "嘉義幫"), ("富邦-嘉義", "9600", "9692", "嘉義幫"),
    ("元大-嘉義", "9800", "0039003800390067", "嘉義幫"),
    ("凱基-虎尾", "9200", "9236", "虎尾幫"), ("富邦-虎尾", "9600", "9697", "虎尾幫"),
    ("元大-虎尾", "9800", "003900380030006c", "虎尾幫"),
]
HERE = Path(__file__).resolve().parent
CACHE = HERE / "data" / "cache"
OUT = HERE / "output"
DAYTRADE_BROKER_FILE = HERE / "data" / "隔日沖券商.csv"

INDUSTRY_TYPES = ["01", "02", "03", "04", "05", "06", "08", "09", "10", "11", "12",
                  "14", "15", "16", "17", "18", "19", "20", "21", "22", "23", "24",
                  "25", "26", "27", "28", "29", "30", "31", "35", "36", "37", "38"]


# ================================================================ 工具
def to_num(s) -> float:
    if s is None:
        return math.nan
    s = str(s).replace(",", "").strip()
    if s in ("", "--", "---", "X", "-"):
        return math.nan
    try:
        return float(s)
    except ValueError:
        return math.nan


def tick_size(p: float) -> float:
    """台股升降單位（股票）。"""
    if p < 10:
        return 0.01
    if p < 50:
        return 0.05
    if p < 100:
        return 0.1
    if p < 500:
        return 0.5
    if p < 1000:
        return 1.0
    return 5.0


def round_tick(p: float, mode: str = "near") -> float:
    """依升降單位取整。mode: up / down / near"""
    if p is None or (isinstance(p, float) and math.isnan(p)):
        return math.nan
    t = tick_size(p)
    q = round(p / t, 6)
    q = math.ceil(q) if mode == "up" else math.floor(q) if mode == "down" else round(q)
    return round(q * t, 2)


def limit_prices(prev_close: float) -> tuple[float, float]:
    """漲停（向下取整）、跌停（向上取整）。"""
    return round_tick(prev_close * 1.1, "down"), round_tick(prev_close * 0.9, "up")


def nz(v, d=0.0):
    return d if v is None or (isinstance(v, float) and math.isnan(v)) else v


# ================================================================ 抓資料
class TWSE:
    def __init__(self, sleep: float = 1.5):
        if requests is None:
            raise RuntimeError("請先安裝 requests：pip3 install requests")
        self.s = requests.Session()
        self.s.headers.update({
            "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"),
            "Accept": "application/json,text/plain,*/*",
        })
        self.sleep = sleep
        CACHE.mkdir(parents=True, exist_ok=True)

    def get(self, path: str, params: dict, cache_key: str | None = None, retry: int = 3) -> dict:
        if cache_key:
            f = CACHE / f"{cache_key}.json"
            if f.exists():
                return json.loads(f.read_text(encoding="utf-8"))
        last = None
        for i in range(retry):
            try:
                r = self.s.get(f"{BASE}{path}", params={**params, "response": "json"}, timeout=20)
                r.raise_for_status()
                js = r.json()
                time.sleep(self.sleep)  # 證交所有頻率限制，勿調太低
                if cache_key and js.get("stat") == "OK" and (js.get("data") or js.get("tables")):
                    (CACHE / f"{cache_key}.json").write_text(json.dumps(js, ensure_ascii=False), encoding="utf-8")
                return js
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(3 * (i + 1))
        raise RuntimeError(f"抓取失敗 {path} {params}: {last}")

    def daily(self, date):
        return self.get("/afterTrading/MI_INDEX", {"date": date, "type": "ALLBUT0999"}, f"MI_ALL_{date}")

    def industry(self, date, code):
        return self.get("/afterTrading/MI_INDEX", {"date": date, "type": code}, f"MI_{code}_{date}")

    def daytrade(self, date):
        return self.get("/dayTrading/TWTB4U", {"date": date}, f"TWTB4U_{date}")

    def t86(self, date):
        return self.get("/fund/T86", {"date": date, "selectType": "ALLBUT0999"}, f"T86_{date}")

    def margin(self, date):
        return self.get("/marginTrading/MI_MARGN", {"date": date, "selectType": "ALL"}, f"MARGN_{date}")

    def sbl(self, date):
        return self.get("/marginTrading/TWT93U", {"date": date}, f"TWT93U_{date}")

    def broker_page(self, a: str, b: str, date: str) -> str | None:
        """某券商分點某日的買賣超排行（金額，仟元）。快取到 data/cache。"""
        f = CACHE / f"BRK_{date}_{a}_{b}.html"
        if f.exists():
            return f.read_text(encoding="utf-8")
        d = dt.datetime.strptime(date, "%Y%m%d")
        ds = f"{d.year}-{d.month}-{d.day}"
        try:
            r = self.s.get(BROKER_URL, params={"a": a, "b": b, "c": "B", "e": ds, "f": ds}, timeout=20)
            r.raise_for_status()
            html = r.content.decode("cp950", errors="replace")
            time.sleep(1.0)
        except Exception as e:  # noqa: BLE001
            print(f"   ⚠ 分點 {a}/{b} 抓取失敗：{e}")
            return None
        m = re.search(r"資料日期：(\d{8})", html)
        if not m or m.group(1) != date:
            return None  # 網站還沒更新到這一天
        f.write_text(html, encoding="utf-8")
        return html

    def tpex(self):
        """櫃買中心上櫃股票每日收盤行情（最新一個交易日）。失敗回傳 None。"""
        try:
            r = self.s.get(TPEX_URL, timeout=60)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            print(f"   ⚠ 上櫃行情抓取失敗（略過）：{e}")
            return None

    def tdcc(self) -> str | None:
        """集保股權分散表（最新一週，CSV）。失敗回傳 None。"""
        try:
            r = self.s.get(TDCC_URL, timeout=60)
            r.raise_for_status()
            r.encoding = "utf-8"
            return r.text
        except Exception as e:  # noqa: BLE001
            print(f"   ⚠ 集保股權分散表抓取失敗（略過）：{e}")
            return None


# ================================================================ 解析
def find_table(js: dict, keyword: str) -> dict | None:
    for t in js.get("tables", []) or []:
        if t and keyword in (t.get("title") or ""):
            return t
    return None


def parse_quotes(js: dict, date: str) -> pd.DataFrame:
    t = find_table(js, "每日收盤行情")
    if not t:
        return pd.DataFrame()
    rows = []
    for x in t["data"]:
        sign = -1 if "-" in str(x[9]) else 1
        chg = to_num(x[10])
        rows.append({
            "date": date, "code": x[0].strip(), "name": x[1].strip(),
            "volume": to_num(x[2]), "value": to_num(x[4]),
            "open": to_num(x[5]), "high": to_num(x[6]), "low": to_num(x[7]), "close": to_num(x[8]),
            "change": sign * (0.0 if math.isnan(chg) else chg),
        })
    return pd.DataFrame(rows)


def parse_sector_index(js: dict) -> pd.DataFrame:
    t = find_table(js, "價格指數(臺灣證券交易所)")
    if not t:
        return pd.DataFrame()
    rows = [{"指數": x[0], "收盤": to_num(x[1]), "漲跌%": to_num(x[4])} for x in t["data"] if "類指數" in x[0]]
    return pd.DataFrame(rows).sort_values("漲跌%", ascending=False) if rows else pd.DataFrame()


def parse_industry_map(js_by_code: dict[str, dict]) -> dict[str, str]:
    m = {}
    for js in js_by_code.values():
        t = find_table(js, "每日收盤行情")
        if not t:
            continue
        name = t["title"].split("每日收盤行情(")[-1].rstrip(")")
        for x in t["data"]:
            m[x[0].strip()] = name
    return m


def parse_daytrade(js: dict) -> pd.DataFrame:
    t = find_table(js, "當日沖銷交易標的")
    if not t:
        return pd.DataFrame(columns=["code", "dt_flag", "dt_shares"])
    return pd.DataFrame([{"code": x[0].strip(), "dt_flag": x[2].strip(), "dt_shares": to_num(x[3])}
                         for x in t["data"]])


def parse_t86(js: dict) -> pd.DataFrame:
    if js.get("stat") != "OK" or not js.get("data"):
        return pd.DataFrame(columns=["code", "foreign", "trust", "dealer"])
    return pd.DataFrame([{
        "code": x[0].strip(),
        "foreign": to_num(x[4]) / 1000,  # 張
        "trust": to_num(x[10]) / 1000,
        "dealer": to_num(x[11]) / 1000,
    } for x in js["data"]])


def parse_margin(js: dict) -> pd.DataFrame:
    """MI_MARGN：融資 / 融券（單位：張）"""
    t = find_table(js, "融資融券彙總")
    cols = ["code", "margin_bal", "margin_chg", "short_bal", "short_chg"]
    if not t:
        return pd.DataFrame(columns=cols)
    rows = []
    for x in t["data"]:
        mb, mp, sb, sp = to_num(x[6]), to_num(x[5]), to_num(x[12]), to_num(x[11])
        rows.append({"code": x[0].strip(), "margin_bal": mb, "margin_chg": mb - mp,
                     "short_bal": sb, "short_chg": sb - sp})
    return pd.DataFrame(rows, columns=cols)


def parse_sbl(js: dict) -> pd.DataFrame:
    """TWT93U：借券賣出（單位：股 → 張）"""
    cols = ["code", "sbl_bal", "sbl_chg", "sbl_sell"]
    if js.get("stat") != "OK" or not js.get("data"):
        return pd.DataFrame(columns=cols)
    rows = []
    for x in js["data"]:
        prev, sell, bal = to_num(x[8]), to_num(x[9]), to_num(x[12])
        rows.append({"code": x[0].strip(), "sbl_bal": bal / 1000, "sbl_chg": (bal - prev) / 1000,
                     "sbl_sell": sell / 1000})
    return pd.DataFrame(rows, columns=cols)


def parse_tdcc(text: str) -> tuple[str | None, pd.DataFrame]:
    """集保分散表 → (資料日期, DataFrame[code, big_pct])；持股分級 15 = 1,000,001 股以上（千張大戶）"""
    if not text:
        return None, pd.DataFrame(columns=["code", "big_pct"])
    df = pd.read_csv(io.StringIO(text), dtype=str)
    df.columns = [c.strip() for c in df.columns]
    df["證券代號"] = df["證券代號"].str.strip()
    df = df[df["持股分級"].str.strip() == "15"]
    date = df["資料日期"].iloc[0].strip() if len(df) else None
    out = pd.DataFrame({"code": df["證券代號"], "big_pct": pd.to_numeric(df["占集保庫存數比例%"], errors="coerce")})
    return date, out


def tdcc_with_change(api: TWSE) -> pd.DataFrame:
    """回傳 code, big_pct, big_chg（與上一份快取的週資料相比）"""
    text = api.tdcc()
    date, cur = parse_tdcc(text)
    if date is None:  # 抓不到就用最近一次的快取
        olds = sorted(CACHE.glob("TDCC_*.csv"))
        if not olds:
            return pd.DataFrame(columns=["code", "big_pct", "big_chg"])
        print(f"   ⓘ 集保使用快取 {olds[-1].name}")
        cur = pd.read_csv(olds[-1], dtype={"code": str})
        if len(olds) >= 2:
            prev = pd.read_csv(olds[-2], dtype={"code": str}).rename(columns={"big_pct": "prev_pct"})
            cur = cur.merge(prev, on="code", how="left")
            cur["big_chg"] = cur["big_pct"] - cur["prev_pct"]
            return cur.drop(columns=["prev_pct"])
        cur["big_chg"] = math.nan
        return cur
    (CACHE / f"TDCC_{date}.csv").write_text(cur.to_csv(index=False), encoding="utf-8")
    olds = sorted(p for p in CACHE.glob("TDCC_*.csv") if p.stem != f"TDCC_{date}")
    if olds:
        prev = pd.read_csv(olds[-1], dtype={"code": str})
        cur = cur.merge(prev.rename(columns={"big_pct": "prev_pct"}), on="code", how="left")
        cur["big_chg"] = cur["big_pct"] - cur["prev_pct"]
        cur = cur.drop(columns=["prev_pct"])
    else:
        cur["big_chg"] = math.nan  # 第一次執行沒有前一週可比
    return cur


def inst_streaks(t86_list: list[pd.DataFrame]) -> pd.DataFrame:
    """t86_list：由新到舊的 T86。回傳外資 / 投信連續買(+)賣(−)超天數。"""
    res = {}
    for who in ("foreign", "trust"):
        streak, alive = {}, {}
        for i, df in enumerate(t86_list):
            s = dict(zip(df["code"], df[who]))
            codes = set(s) | set(streak)
            for c in codes:
                v = s.get(c, 0.0)
                sign = 1 if v > 0 else -1 if v < 0 else 0
                if i == 0:
                    streak[c], alive[c] = sign, sign != 0
                elif alive.get(c) and sign == (1 if streak[c] > 0 else -1):
                    streak[c] += sign
                else:
                    alive[c] = False
        res[who] = streak
    codes = set(res["foreign"]) | set(res["trust"])
    return pd.DataFrame([{"code": c, "f_streak": res["foreign"].get(c, 0), "t_streak": res["trust"].get(c, 0)}
                         for c in codes], columns=["code", "f_streak", "t_streak"])


_ROW_RE = re.compile(
    r"(?:GenLink2stk\('A[A-Z](\w+)','([^']*)'\)|Link2Stk\('(\w+)'\);?\\?\"?>([^<]*)<)"
    r"[\s\S]*?<td[^>]*>\s*(-?[\d,]+)\s*</td>\s*<td[^>]*>\s*(-?[\d,]+)\s*</td>\s*<td[^>]*>\s*(-?[\d,]+)\s*</td>")


def parse_broker_page(html: str) -> list[dict]:
    """解析分點進出排行：回傳 [{code, name, buy, sell, net}]（仟元）。"""
    out = []
    for m in _ROW_RE.finditer(html or ""):
        code = m.group(1) or m.group(3)
        name = m.group(2) or re.sub(r"^\w+?(?=[^\x00-\x7f])", "", (m.group(4) or "").strip())
        buy, sell, net = (to_num(x) for x in m.group(5, 6, 7))
        if code and not math.isnan(net):
            out.append({"code": code, "name": name, "buy": buy, "sell": sell, "net": net})
    return out


def load_daytrade_brokers() -> list[tuple[str, str, str, str]]:
    """讀 data/隔日沖券商.csv（可自行增刪）；沒有就用預設名單並寫出檔案。"""
    if DAYTRADE_BROKER_FILE.exists():
        df = pd.read_csv(DAYTRADE_BROKER_FILE, dtype=str, encoding="utf-8-sig").fillna("")
        return [(r["名稱"], r["總公司代號"], r["分點代號"], r.get("類別", "")) for _, r in df.iterrows() if r["名稱"]]
    DAYTRADE_BROKER_FILE.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(DEFAULT_DAYTRADE_BROKERS, columns=["名稱", "總公司代號", "分點代號", "類別"]) \
        .to_csv(DAYTRADE_BROKER_FILE, index=False, encoding="utf-8-sig")
    return DEFAULT_DAYTRADE_BROKERS


def _fmt_amt(v_k: float) -> str:
    """仟元 → '1.2億' 或 '350萬'"""
    return f"{v_k / 1e5:.1f}億" if v_k >= 1e4 else f"{v_k / 10:.0f}萬"


def daytrade_broker_flows(api: "TWSE", date: str) -> pd.DataFrame:
    """隔日沖分點當日買賣超彙總：code, dn_net(仟元), dn_brokers(說明)。"""
    brokers = load_daytrade_brokers()
    per = {}
    ok = 0
    for name, a, b, _ in brokers:
        html = api.broker_page(a, b, date)
        if html is None:
            continue
        ok += 1
        for row in parse_broker_page(html):
            d = per.setdefault(row["code"], {"net": 0.0, "who": []})
            d["net"] += row["net"]
            if abs(row["net"]) >= 1000:  # 1,000 仟元 = 0.1 億以上才列名
                d["who"].append((name, row["net"]))
    print(f"   ✓ 隔日沖分點 {ok}/{len(brokers)} 個抓到資料")
    rows = []
    for code, d in per.items():
        who = sorted(d["who"], key=lambda x: -abs(x[1]))[:3]
        txt = "、".join(f"{n}{'買' if v > 0 else '賣'}{_fmt_amt(abs(v))}" for n, v in who)
        rows.append({"code": code, "dn_net": d["net"], "dn_brokers": txt})
    return pd.DataFrame(rows, columns=["code", "dn_net", "dn_brokers"])


def _pick(d: dict, *names):
    for n in names:
        if n in d and d[n] not in (None, ""):
            return d[n]
    return None


def parse_tpex(js) -> tuple[str | None, pd.DataFrame]:
    """TPEx OpenAPI → (資料日 YYYYMMDD, 行情 DataFrame)"""
    if not js:
        return None, pd.DataFrame()
    rows, date = [], None
    for x in js:
        code = str(_pick(x, "SecuritiesCompanyCode", "Code", "代號") or "").strip()
        close = to_num(_pick(x, "Close", "ClosingPrice", "收盤"))
        if not code or math.isnan(close):
            continue
        d = str(_pick(x, "Date", "日期") or "").strip()
        if d and date is None:
            date = (str(int(d[:-4]) + 1911) + d[-4:]) if len(d) == 7 else d.replace("/", "")
        rows.append({
            "code": code, "name": str(_pick(x, "CompanyName", "Name", "名稱") or "").strip(),
            "open": to_num(_pick(x, "Open", "OpeningPrice")), "high": to_num(_pick(x, "High", "HighestPrice")),
            "low": to_num(_pick(x, "Low", "LowestPrice")), "close": close,
            "change": nz(to_num(_pick(x, "Change", "漲跌")), 0.0),
            "volume": to_num(_pick(x, "TradingShares", "TradeVolume")),
            "value": to_num(_pick(x, "TransactionAmount", "TradeValue")),
        })
    return date, pd.DataFrame(rows)


def tpex_features(api: "TWSE") -> pd.DataFrame:
    """上櫃股：每天存一份快照到 data/cache，累積多天後就能算 ATR、均線。"""
    date, df = parse_tpex(api.tpex())
    if date and len(df):
        df.to_csv(CACHE / f"TPEX_{date}.csv", index=False)
        print(f"   ✓ 上櫃 {date} {len(df)} 檔")
    files = sorted(CACHE.glob("TPEX_*.csv"))[-25:]
    if not files:
        return pd.DataFrame()
    hist = pd.concat([pd.read_csv(f, dtype={"code": str}).assign(date=f.stem[5:]) for f in files], ignore_index=True)
    feat = compute_features(hist)
    feat["industry"] = "上櫃"
    feat["market"] = "otc"
    return feat


# ================================================================ 計算
def compute_features(hist: pd.DataFrame) -> pd.DataFrame:
    hist = hist.sort_values(["code", "date"]).copy()
    g = hist.groupby("code", group_keys=False)
    hist["prev_close"] = g["close"].shift(1)
    hist["tr"] = pd.concat([hist["high"] - hist["low"],
                            (hist["high"] - hist["prev_close"]).abs(),
                            (hist["low"] - hist["prev_close"]).abs()], axis=1).max(axis=1)
    hist["atr14"] = g["tr"].transform(lambda s: s.rolling(14, min_periods=1).mean())
    hist["ma5"] = g["close"].transform(lambda s: s.rolling(5).mean())
    hist["ma20"] = g["close"].transform(lambda s: s.rolling(20, min_periods=15).mean())
    hist["avg_value20"] = g["value"].transform(lambda s: s.shift(1).rolling(20, min_periods=10).mean())
    hist["close_5d_ago"] = g["close"].shift(5)

    d = hist[hist["date"] == hist["date"].max()].copy()
    d["ret1"] = (d["close"] / (d["close"] - d["change"]) - 1) * 100
    d["ret5"] = (d["close"] / d["close_5d_ago"] - 1) * 100
    d["atr_pct"] = d["atr14"] / d["close"] * 100
    d["rel_vol"] = d["value"] / d["avg_value20"]
    rng = (d["high"] - d["low"]).replace(0, math.nan)
    d["close_pos"] = ((d["close"] - d["low"]) / rng).fillna(0.5)
    d["upper_shadow"] = ((d["high"] - d[["open", "close"]].max(axis=1)) / rng).fillna(0)
    d["value_e8"] = d["value"] / 1e8
    d["avg_value_e8"] = d["avg_value20"] / 1e8
    d["limit_up_today"] = d["ret1"] >= 9.4
    d["limit_dn_today"] = d["ret1"] <= -9.4
    return d


def sector_ranking(feat: pd.DataFrame) -> pd.DataFrame:
    f = feat.dropna(subset=["ret1", "value"]).copy()
    f = f[f["value"] > 0]
    f["w1"] = f["ret1"] * f["value"]
    f["w5"] = f["ret5"].fillna(0) * f["value"]
    agg = f.groupby("industry").agg(檔數=("code", "count"), 上漲家數=("ret1", lambda s: int((s > 0).sum())),
                                    成交值=("value", "sum"), w1=("w1", "sum"), w5=("w5", "sum"))
    agg["當日漲幅%"] = (agg["w1"] / agg["成交值"]).round(2)
    agg["5日漲幅%"] = (agg["w5"] / agg["成交值"]).round(2)
    agg["成交值億"] = (agg["成交值"] / 1e8).round(0)
    agg = agg.drop(columns=["w1", "w5", "成交值"]).sort_values("當日漲幅%", ascending=False)
    agg.insert(0, "排名", range(1, len(agg) + 1))
    agg = agg.reset_index().rename(columns={"industry": "產業"})
    return agg[["排名", "產業", "檔數", "上漲家數", "成交值億", "當日漲幅%", "5日漲幅%"]]


def chip_scores(r) -> tuple[float, float, str]:
    """回傳 (多方籌碼分, 空方籌碼分, 說明)"""
    L = S = 0.0
    notes = []
    fs, ts = int(nz(r.get("f_streak"))), int(nz(r.get("t_streak")))
    if fs >= 2:
        L += 1; notes.append(f"外資連買{fs}天")
    if fs <= -2:
        S += 1; notes.append(f"外資連賣{-fs}天")
    if ts >= 2:
        L += 1; notes.append(f"投信連買{ts}天")
    if ts <= -2:
        S += 1; notes.append(f"投信連賣{-ts}天")
    net = nz(r.get("foreign")) + nz(r.get("trust"))
    if net > 0:
        L += 0.5
    elif net < 0:
        S += 0.5
    mb, mc = nz(r.get("margin_bal")), nz(r.get("margin_chg"))
    if mb > 0:
        pct = mc / max(mb - mc, 1) * 100
        if r["ret1"] > 0 and mc < 0:
            L += 0.5; notes.append("價漲資減")
        if pct > 3:
            L -= 0.5; S += 0.5; notes.append(f"融資增{pct:.1f}%")
    sbl_sell = nz(r.get("sbl_sell"))
    if sbl_sell > 0 and nz(r.get("volume")) > 0 and sbl_sell / (r["volume"] / 1000) > 0.03:
        S += 0.5; L -= 0.5; notes.append(f"借券賣出{sbl_sell:,.0f}張")
    dn = nz(r.get("dn_net"))
    if dn and nz(r.get("value")) > 0:
        ratio = dn * 1000 / r["value"] * 100  # 隔日沖淨買超占當日成交值 %
        who = r.get("dn_brokers") or ""
        if ratio >= 8:
            L -= 1.5; S += 1.5; notes.append(f"⚠隔日沖大買{_fmt_amt(dn)}({ratio:.0f}%)：{who}")
        elif ratio >= 3:
            L -= 1; S += 1; notes.append(f"⚠隔日沖買{_fmt_amt(dn)}({ratio:.0f}%)：{who}")
        elif ratio <= -3:
            notes.append(f"隔日沖已倒貨{_fmt_amt(-dn)}")
    bc = r.get("big_chg")
    if bc is not None and not (isinstance(bc, float) and math.isnan(bc)):
        if bc > 0.2:
            L += 0.5; notes.append(f"大戶+{bc:.2f}%")
        elif bc < -0.2:
            S += 0.5; notes.append(f"大戶{bc:.2f}%")
    return round(L, 1), round(S, 1), "、".join(notes)


def score_long(r) -> float:
    s = min(r["rel_vol"], 4) * 1.5 + r["close_pos"] * 2 + min(r["atr_pct"], 8) / 2 + r["chip_long"]
    if r["limit_up_today"]:
        s -= 1  # 漲停隔日常跳空，追價風險較高
    return round(s, 2)


def score_short(r) -> float:
    s = min(r["rel_vol"], 4) * 1.0 + (1 - r["close_pos"]) * 2 + min(r["atr_pct"], 8) / 2 + r["chip_short"]
    if r["short_type"] in ("高檔爆量長上影", "隔日沖倒貨"):
        s += 1
    return round(s, 2)


def trade_levels(r, side: str = "long", stop_atr: float = 0.35) -> dict:
    """依前一日 H/L/C 與 ATR 計算隔日點位。"""
    h, l, c, atr = r["high"], r["low"], r["close"], r["atr14"]
    P = (h + l + c) / 3
    R1, S1 = 2 * P - l, 2 * P - h
    R2, S2 = P + (h - l), P - (h - l)
    lu, ld = limit_prices(c)
    out = {"P": round_tick(P), "R1": round_tick(R1), "R2": round_tick(R2),
           "S1": round_tick(S1), "S2": round_tick(S2), "漲停": lu, "跌停": ld}
    if side == "long":
        e = round_tick(h + tick_size(h), "up")
        out.update({
            "突破進場": e,
            "突破停損": round_tick(max(P, e - stop_atr * atr), "down"),
            # 目標價不超過「漲停前一檔」，且目標2 ≥ 目標1
            "目標1": round_tick(min(e + 0.5 * atr, lu - tick_size(lu)), "down"),
            "目標2": round_tick(min(e + 1.0 * atr, lu - tick_size(lu)), "down"),
            "拉回進場": round_tick(P),
            "拉回停損": round_tick(P - stop_atr * atr, "down"),
        })
    else:
        e = round_tick(l - tick_size(l), "down")
        out.update({
            "跌破放空": e,
            "空單停損": round_tick(min(P, e + stop_atr * atr), "up"),
            # 目標價不低於「跌停後一檔」，且目標2 ≤ 目標1
            "目標1": round_tick(max(e - 0.5 * atr, ld + tick_size(ld)), "up"),
            "目標2": round_tick(max(e - 1.0 * atr, ld + tick_size(ld)), "up"),
            "反彈空點": round_tick(P),
            "反彈空停損": round_tick(P + stop_atr * atr, "up"),
        })
    return out


def screen(feat: pd.DataFrame, min_value: float, min_avg_value: float, min_atr: float,
           min_price: float, top: int, top_short: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    f = feat[feat["code"].str.fullmatch(r"\d{4}") & feat["can_daytrade"]].copy()
    f = f[(f["value_e8"] >= min_value) & (f["avg_value_e8"] >= min_avg_value) &
          (f["atr_pct"] >= min_atr) & (f["close"] >= min_price)]

    longs = f[(f["ret1"] > 0) & (f["close"] > f["ma5"]) & (f["ma5"] > f["ma20"]) & (f["close_pos"] >= 0.6)].copy()
    longs["score"] = longs.apply(score_long, axis=1) if len(longs) else []
    longs = longs.sort_values("score", ascending=False).head(top)

    # 放空：必須可先賣後買（無暫停註記）、非跌停鎖死
    s = f[(f["dt_flag"] != "Y") & (~f["limit_dn_today"])].copy()
    weak = (s["ret1"] < 0) & (s["close"] < s["ma5"]) & (s["close_pos"] <= 0.35)
    reversal = (s["upper_shadow"] >= 0.5) & (s["rel_vol"] >= 1.3) & (s["ret5"] >= 10) & (s["close_pos"] <= 0.5)
    below20 = (s["close"] < s["ma20"]) & (s["ret1"] < 0) & (s["chip_short"] >= 1)
    s["short_type"] = ""
    s.loc[below20, "short_type"] = "跌破月線＋法人賣"
    s.loc[weak, "short_type"] = "弱勢續跌"
    s.loc[reversal, "short_type"] = "高檔爆量長上影"
    if "dn_net" in s:
        dn_ratio = s["dn_net"].fillna(0) * 1000 / s["value"] * 100
        dump = (dn_ratio >= 5) & (s["close_pos"] >= 0.5)
        s.loc[dump, "short_type"] = "隔日沖倒貨"
    shorts = s[s["short_type"] != ""].copy()
    shorts["score"] = shorts.apply(score_short, axis=1) if len(shorts) else []
    shorts = shorts.sort_values("score", ascending=False).head(top_short)
    return longs, shorts


def build_table(df: pd.DataFrame, side: str) -> pd.DataFrame:
    rows = []
    for _, r in df.iterrows():
        base = {
            "代號": r["code"], "名稱": r["name"], "產業": r["industry"],
            "開": r["open"], "高": r["high"], "低": r["low"], "收": r["close"],
            "漲跌%": round(r["ret1"], 2), "5日%": round(r["ret5"], 2),
            "成交值億": round(r["value_e8"], 1), "量比": round(r["rel_vol"], 2),
            "ATR14": round(r["atr14"], 2), "ATR%": round(r["atr_pct"], 2),
            "當沖比%": None if math.isnan(nz(r["dt_ratio"], math.nan)) else round(r["dt_ratio"], 1),
            "暫停先賣註記": r["dt_flag"],
            "外資張": round(nz(r["foreign"])), "投信張": round(nz(r["trust"])),
            "外資連續": int(nz(r["f_streak"])), "投信連續": int(nz(r["t_streak"])),
            "融資增減": None if math.isnan(nz(r["margin_chg"], math.nan)) else int(r["margin_chg"]),
            "借券賣出張": None if math.isnan(nz(r["sbl_sell"], math.nan)) else int(r["sbl_sell"]),
            "千張大戶%": None if math.isnan(nz(r["big_pct"], math.nan)) else round(r["big_pct"], 2),
            "大戶週增減": None if math.isnan(nz(r["big_chg"], math.nan)) else round(r["big_chg"], 2),
            "籌碼分": r["chip_long"] if side == "long" else r["chip_short"],
            "籌碼說明": r["chip_note"],
            "隔日沖淨買億": None if math.isnan(nz(r.get("dn_net"), math.nan)) else round(r["dn_net"] / 1e5, 2),
        }
        if side == "long":
            base["昨日漲停"] = bool(r["limit_up_today"])
        else:
            base["放空類型"] = r["short_type"]
        base["評分"] = r["score"]
        base.update(trade_levels(r, side))
        rows.append(base)
    return pd.DataFrame(rows)


# ================================================================ 主流程
def collect(api: TWSE, end_date: str, n_days: int):
    frames, dates, d = [], [], dt.datetime.strptime(end_date, "%Y%m%d")
    last_js, tries = None, 0
    while len(frames) < n_days and tries < n_days * 2 + 15:
        tries += 1
        if d.weekday() < 5:
            ds = d.strftime("%Y%m%d")
            js = api.daily(ds)
            if js.get("stat") == "OK":
                q = parse_quotes(js, ds)
                if not q.empty:
                    frames.append(q)
                    dates.append(ds)
                    if last_js is None:
                        last_js = js
                    print(f"  ✓ {ds} {len(q)} 檔")
        d -= dt.timedelta(days=1)
    if not frames:
        raise RuntimeError("抓不到任何行情資料，請確認日期或網路")
    return pd.concat(frames, ignore_index=True), dates, last_js  # dates：由新到舊


def first_available(fetch, parse, dates: list[str], label: str) -> pd.DataFrame:
    """融資券、借券資料晚上才公布，找不到當天就用前一個交易日。"""
    for ds in dates[:3]:
        try:
            df = parse(fetch(ds))
            if len(df):
                if ds != dates[0]:
                    print(f"   ⓘ {label} 使用 {ds} 資料（當天尚未公布）")
                return df
        except RuntimeError:
            continue
    print(f"   ⚠ {label} 無資料")
    return parse({})


def main():
    ap = argparse.ArgumentParser(description="台股當沖選股與進出場點位")
    ap.add_argument("--date", default=dt.date.today().strftime("%Y%m%d"), help="資料日 YYYYMMDD（預設今天）")
    ap.add_argument("--days", type=int, default=25, help="抓取的歷史交易日數（≥21）")
    ap.add_argument("--min-value", type=float, default=15, help="當日成交值下限（億）")
    ap.add_argument("--min-avg-value", type=float, default=5, help="20 日均成交值下限（億）")
    ap.add_argument("--min-atr", type=float, default=3, help="ATR%% 下限")
    ap.add_argument("--min-price", type=float, default=20, help="股價下限")
    ap.add_argument("--top", type=int, default=30, help="多方候選數")
    ap.add_argument("--top-short", type=int, default=15, help="空方候選數")
    ap.add_argument("--streak-days", type=int, default=10, help="計算法人連續買賣的天數")
    ap.add_argument("--no-tdcc", action="store_true", help="不抓集保股權分散表")
    args = ap.parse_args()

    api = TWSE()
    print("① 抓取歷史行情 …")
    hist, dates, last_js = collect(api, args.date, max(args.days, 21))
    last = dates[0]
    print(f"   最後交易日 = {last}")

    print("② 抓取產業分類 / 當沖標的 …")
    ind_map = parse_industry_map({c: api.industry(last, c) for c in INDUSTRY_TYPES})
    dtr = parse_daytrade(api.daytrade(last))

    print("③ 抓取籌碼：三大法人、融資融券、借券、集保 …")
    t86_list = []
    for ds in dates[:args.streak_days]:
        try:
            t86_list.append(parse_t86(api.t86(ds)))
        except RuntimeError as e:
            print(f"   ⚠ T86 {ds} 失敗：{e}")
            t86_list.append(parse_t86({}))
    t86_today = t86_list[0] if t86_list else parse_t86({})
    if t86_today.empty:
        print("   ⚠ 當天三大法人尚未公布（約 15:00 後）")
    streaks = inst_streaks([t for t in t86_list if not t.empty])
    margin = first_available(api.margin, parse_margin, dates, "融資融券")
    sbl = first_available(api.sbl, parse_sbl, dates, "借券賣出")
    tdcc = pd.DataFrame(columns=["code", "big_pct", "big_chg"]) if args.no_tdcc else tdcc_with_change(api)
    try:
        dnf = daytrade_broker_flows(api, last)
    except Exception as e:  # noqa: BLE001
        print(f"   ⚠ 隔日沖分點資料失敗（略過）：{e}")
        dnf = pd.DataFrame(columns=["code", "dn_net", "dn_brokers"])

    print("④ 計算指標 …")
    feat = compute_features(hist)
    feat["industry"] = feat["code"].map(ind_map).fillna("其他/ETF")
    for df in (dtr, t86_today, streaks, margin, sbl, tdcc, dnf):
        feat = feat.merge(df, on="code", how="left")
    feat["can_daytrade"] = feat["dt_shares"].notna()
    feat["dt_flag"] = feat["dt_flag"].fillna("")
    feat["dt_ratio"] = feat["dt_shares"] / feat["volume"] * 100
    for c in ("foreign", "trust", "dealer", "f_streak", "t_streak"):
        feat[c] = feat[c].fillna(0)
    cs = feat.apply(chip_scores, axis=1, result_type="expand")
    feat["chip_long"], feat["chip_short"], feat["chip_note"] = cs[0], cs[1], cs[2]

    stocks = feat[feat["code"].str.fullmatch(r"\d{4}")]
    sectors = sector_ranking(stocks)
    sec_idx = parse_sector_index(last_js)
    longs, shorts = screen(feat, args.min_value, args.min_avg_value, args.min_atr, args.min_price,
                           args.top, args.top_short)
    long_tbl, short_tbl = build_table(longs, "long"), build_table(shorts, "short")
    top_value = (stocks.sort_values("value", ascending=False).head(30)
                 [["code", "name", "industry", "close", "ret1", "value_e8", "atr_pct", "rel_vol", "foreign", "trust"]]
                 .round(2))

    OUT.mkdir(exist_ok=True)
    enc = "utf-8-sig"  # Excel 開啟不亂碼
    sectors.to_csv(OUT / f"{last}_產業漲幅排行.csv", index=False, encoding=enc)
    sec_idx.to_csv(OUT / f"{last}_類股指數.csv", index=False, encoding=enc)
    long_tbl.to_csv(OUT / f"{last}_多方候選_點位.csv", index=False, encoding=enc)
    short_tbl.to_csv(OUT / f"{last}_空方候選_點位.csv", index=False, encoding=enc)
    top_value.to_csv(OUT / f"{last}_成交值前30.csv", index=False, encoding=enc)

    # 全部個股（給網站搜尋用）：上市 + 上櫃
    feat["market"] = "tse"
    try:
        otc = tpex_features(api)
    except Exception as e:  # noqa: BLE001
        print(f"   ⚠ 上櫃資料處理失敗（略過）：{e}")
        otc = pd.DataFrame()
    cols = ["code", "name", "industry", "market", "open", "high", "low", "close", "ret1", "ret5", "atr14", "atr_pct",
            "ma5", "ma20", "rel_vol", "value_e8", "foreign", "trust", "f_streak", "t_streak",
            "chip_long", "chip_short", "chip_note", "dt_flag", "can_daytrade", "dn_yi", "dn_brokers"]
    otc = otc[~otc["code"].isin(feat["code"])] if len(otc) else otc
    if len(otc):
        otc = otc.merge(dnf, on="code", how="left")
    feat["dn_yi"] = feat["dn_net"] / 1e5
    if len(otc):
        otc["dn_yi"] = otc["dn_net"] / 1e5
    allst = pd.concat([feat.reindex(columns=cols), otc.reindex(columns=cols)], ignore_index=True)
    allst.round(4).to_csv(OUT / f"{last}_全部個股.csv", index=False, encoding=enc)
    print(f"   全部個股：上市 {int((allst['market'] == 'tse').sum())} 檔、上櫃 {int((allst['market'] == 'otc').sum())} 檔")

    def tbl(df):
        if df.empty:
            return "（無）"
        try:
            return df.to_markdown(index=False)
        except ImportError:
            return "```\n" + df.to_string(index=False) + "\n```"

    md = [f"# 當沖候選報告（資料日 {last}，供下一交易日使用）\n",
          "## 產業漲幅排行（成交值加權）\n", tbl(sectors), "\n",
          "## 多方候選與點位\n", tbl(long_tbl), "\n",
          "## 空方候選與點位\n", tbl(short_tbl), "\n",
          "> 多方：突破進場=昨高+1檔，停損=max(P, 進場-0.35ATR)，目標1/2=進場+0.5/1ATR（不超過漲停）。\n"
          "> 空方：跌破放空=昨低-1檔，停損=min(P, 進場+0.35ATR)，目標1/2=進場-0.5/1ATR（不低於跌停）。\n"]
    (OUT / f"{last}_報告.md").write_text("\n".join(md), encoding="utf-8")

    print(f"⑤ 完成 → {OUT}")
    show = lambda t, cols: print(t.head(12)[cols].to_string(index=False)) if not t.empty else print("   （無）")
    print("\n【多方】")
    show(long_tbl, ["代號", "名稱", "收", "漲跌%", "突破進場", "突破停損", "目標1", "目標2", "籌碼分"])
    print("\n【空方】")
    show(short_tbl, ["代號", "名稱", "收", "漲跌%", "放空類型", "跌破放空", "空單停損", "目標1", "目標2", "籌碼分"])
    print("\n看儀表板：python3 dashboard.py")


if __name__ == "__main__":
    main()
