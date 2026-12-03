#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把 output/ 的選股結果轉成網站用的 JSON（docs/data/）。
GitHub Actions 每天會自動執行；在自己電腦上也可以手動跑：

  python3 daytrade_screener.py
  python3 export_web.py
  git add docs && git commit -m "update" && git push
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
OUT = HERE / "output"
WEB = HERE / "docs" / "data"
KEEP = 20  # 網站保留最近幾個交易日的名單


def read_csv(p: Path) -> list[dict]:
    if not p.exists():
        return []
    df = pd.read_csv(p, encoding="utf-8-sig", dtype={"代號": str})
    rows = []
    for rec in df.to_dict(orient="records"):
        rows.append({k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in rec.items()})
    return rows


STOCK_FIELDS = [  # (網站欄位, CSV 欄位, 小數位)
    ("code", "code", None), ("name", "name", None), ("ind", "industry", None), ("mkt", "market", None),
    ("o", "open", 2), ("h", "high", 2), ("l", "low", 2), ("c", "close", 2),
    ("ret1", "ret1", 2), ("ret5", "ret5", 2), ("atr", "atr14", 3), ("atrp", "atr_pct", 2),
    ("ma5", "ma5", 2), ("ma20", "ma20", 2), ("rv", "rel_vol", 2), ("val", "value_e8", 2),
    ("fi", "foreign", 0), ("it", "trust", 0), ("fs", "f_streak", 0), ("ts", "t_streak", 0),
    ("cl", "chip_long", 1), ("cs", "chip_short", 1), ("note", "chip_note", None),
    ("dtf", "dt_flag", None), ("dt", "can_daytrade", None),
    ("dn", "dn_yi", 2), ("dnb", "dn_brokers", None),  # 隔日沖分點淨買超（億）與分點
]


def export_stocks(date: str) -> int:
    """全部個股 → docs/data/stocks.json（網站搜尋用，欄位精簡）"""
    p = OUT / f"{date}_全部個股.csv"
    if not p.exists():
        return 0
    df = pd.read_csv(p, encoding="utf-8-sig", dtype={"code": str, "dt_flag": str, "dn_brokers": str})
    rows = []
    for rec in df.to_dict(orient="records"):
        if rec.get("market") == "otc" and not re.match(r"^(\d{4}|00\w+)$", str(rec.get("code"))):
            continue  # 上櫃只留股票與 ETF，排除權證等
        row = []
        for _, col, nd in STOCK_FIELDS:
            v = rec.get(col)
            if isinstance(v, float) and math.isnan(v):
                v = None
            elif nd is not None and v is not None:
                v = round(float(v), nd) if nd else int(round(float(v)))
            elif col == "can_daytrade" and v is not None:
                v = bool(v) if not isinstance(v, str) else v.lower() == "true"
            row.append(v)
        rows.append(row)
    payload = {"date": date, "fields": [f for f, _, _ in STOCK_FIELDS], "rows": rows}
    (WEB / "stocks.json").write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return len(rows)


def main():
    WEB.mkdir(parents=True, exist_ok=True)
    dates = sorted({m.group(1) for p in OUT.glob("*_多方候選_點位.csv")
                    if (m := re.match(r"(\d{8})_", p.name))}, reverse=True)
    if not dates:
        raise SystemExit("output/ 沒有選股結果，請先執行 daytrade_screener.py")
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    for d in dates[:KEEP]:
        payload = {
            "date": d, "generated_at": now,
            "longs": read_csv(OUT / f"{d}_多方候選_點位.csv"),
            "shorts": read_csv(OUT / f"{d}_空方候選_點位.csv"),
            "sectors": read_csv(OUT / f"{d}_產業漲幅排行.csv"),
        }
        (WEB / f"{d}.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    (WEB / "latest.json").write_text((WEB / f"{dates[0]}.json").read_text(encoding="utf-8"), encoding="utf-8")
    # 清掉太舊的檔案
    keep = set(dates[:KEEP])
    for p in WEB.glob("2*.json"):
        if p.stem not in keep:
            p.unlink()
    (WEB / "index.json").write_text(json.dumps({"dates": dates[:KEEP], "updated": now}, ensure_ascii=False),
                                    encoding="utf-8")
    n = export_stocks(dates[0])
    print(f"已輸出 {min(len(dates), KEEP)} 天的名單到 {WEB}（最新 {dates[0]}），可搜尋個股 {n} 檔")


if __name__ == "__main__":
    main()
