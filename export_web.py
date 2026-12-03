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
    print(f"已輸出 {min(len(dates), KEEP)} 天的名單到 {WEB}（最新 {dates[0]}）")


if __name__ == "__main__":
    main()
