#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
沖浪儀表板（本機）
==================
讀取 daytrade_screener.py 產出的 output/ 檔案，並每隔幾秒向證交所
基本市況報導（mis.twse.com.tw，約 5 秒延遲）抓即時報價，顯示：
  - 加權 / 櫃買指數
  - 多方、空方候選的現價、觸發狀態（等待 / 已突破 / 達標 / 停損 / 跳空勿追）
  - 價位條：停損 — 進場 — 目標1 — 目標2 與現價位置
  - 產業漲幅排行
  - 一鍵重新執行選股程式

用法：
  python3 dashboard.py            # 只有這台電腦能開 http://127.0.0.1:8050
  python3 dashboard.py --lan      # 同一個 Wi-Fi 的手機也能開（網址含存取金鑰）
  python3 dashboard.py --port 9000 --no-browser

--lan 模式：
  - 終端機會印出手機用的網址（和 QR code，需 pip3 install qrcode）
  - 網址裡的 key 是存取金鑰，存在 data/.dashboard_key，重開也不會變；
    要換金鑰就刪掉那個檔案
  - 手機第一次用含 key 的網址開啟後會記住 30 天，可以「加入主畫面」當 App 用
  - 「重新選股」只允許在這台電腦上按
"""
from __future__ import annotations

import argparse
import http.cookies
import json
import secrets
import socket
import math
import re
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pandas as pd

try:
    import requests
except ImportError:
    requests = None

HERE = Path(__file__).resolve().parent
OUT = HERE / "output"
HTML = HERE / "dashboard.html"
MIS = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
KEY_FILE = HERE / "data" / ".dashboard_key"
LAN = {"enabled": False, "key": None, "url": None}


def lan_ip() -> str:
    """找出這台電腦在區網的 IP。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))  # 不會真的送出封包，只是查路由
        return s.getsockname()[0]
    except OSError:
        pass
    finally:
        s.close()
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "<這台Mac的IP>"  # 系統設定 → Wi-Fi → 詳細資訊 可以查到


def load_key() -> str:
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    if KEY_FILE.exists() and KEY_FILE.read_text().strip():
        return KEY_FILE.read_text().strip()
    k = secrets.token_urlsafe(12)
    KEY_FILE.write_text(k)
    return k


def qr_svg(text: str) -> bytes | None:
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return None
    import io as _io
    try:
        buf = _io.BytesIO()
        qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2).save(buf)
        return buf.getvalue()
    except Exception:  # noqa: BLE001  QR 只是輔助，失敗就只顯示網址
        return None


def print_qr(text: str):
    try:
        import qrcode
        q = qrcode.QRCode(border=1)
        q.add_data(text)
        q.print_ascii(invert=True)
    except Exception:  # noqa: BLE001
        print("（pip3 install qrcode 可以在這裡顯示 QR code）")

# ---------------------------------------------------------------- 讀報告
def available_dates() -> list[str]:
    ds = {m.group(1) for p in OUT.glob("*_多方候選_點位.csv") if (m := re.match(r"(\d{8})_", p.name))}
    return sorted(ds, reverse=True)


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    df = pd.read_csv(path, encoding="utf-8-sig", dtype={"代號": str})
    df = df.astype(object).where(pd.notna(df), None)
    return df.to_dict(orient="records")


def load_report(date: str | None) -> dict:
    dates = available_dates()
    if not dates:
        return {"date": None, "dates": [], "error": "output/ 裡還沒有報告，請先執行 python3 daytrade_screener.py"}
    date = date if date in dates else dates[0]
    return {
        "date": date, "dates": dates,
        "longs": read_csv(OUT / f"{date}_多方候選_點位.csv"),
        "shorts": read_csv(OUT / f"{date}_空方候選_點位.csv"),
        "sectors": read_csv(OUT / f"{date}_產業漲幅排行.csv"),
        "sector_index": read_csv(OUT / f"{date}_類股指數.csv"),
    }


# ---------------------------------------------------------------- 即時報價
class Quotes:
    def __init__(self):
        self.s = None
        self.lock = threading.Lock()
        self.cache: dict[str, tuple[float, dict]] = {}

    def _session(self):
        if self.s is None:
            if requests is None:
                raise RuntimeError("請先安裝 requests：pip3 install requests")
            self.s = requests.Session()
            self.s.headers.update({"User-Agent": "Mozilla/5.0 (Macintosh) Chrome/120 Safari/537.36",
                                   "Referer": "https://mis.twse.com.tw/stock/index.jsp"})
            try:
                self.s.get("https://mis.twse.com.tw/stock/index.jsp", timeout=10)  # 取得 cookie
            except Exception:  # noqa: BLE001
                pass
        return self.s

    @staticmethod
    def _f(v):
        try:
            x = float(v)
            return None if math.isnan(x) else x
        except (TypeError, ValueError):
            return None

    def _parse(self, it: dict) -> dict:
        f = self._f
        bids = [f(x) for x in (it.get("b") or "").split("_") if x]
        asks = [f(x) for x in (it.get("a") or "").split("_") if x]
        z = f(it.get("z"))
        if z is None:  # 這一刻沒有成交 → 用最佳買價 / 前次成交估計
            z = f((it.get("trade") or {}).get("z")) or f(it.get("pz")) or (bids[0] if bids else None)
        return {"code": it.get("c"), "name": it.get("n"), "price": z, "prev": f(it.get("y")),
                "open": f(it.get("o")), "high": f(it.get("h")), "low": f(it.get("l")),
                "vol": f(it.get("v")), "limit_up": f(it.get("u")), "limit_dn": f(it.get("w")),
                "bid": bids[0] if bids else None, "ask": asks[0] if asks else None,
                "time": it.get("t"), "date": it.get("d"), "ts": it.get("tlong")}

    def fetch(self, codes: list[str]) -> dict:
        keys = ["tse_t00.tw", "otc_o00.tw"] + [f"tse_{c}.tw" for c in codes]
        out, errs = {}, []
        s = self._session()
        for i in range(0, len(keys), 40):
            chunk = keys[i:i + 40]
            try:
                r = s.get(MIS, params={"ex_ch": "|".join(chunk), "json": "1", "delay": "0",
                                       "_": int(time.time() * 1000)}, timeout=10)
                r.raise_for_status()
                for it in r.json().get("msgArray", []):
                    q = self._parse(it)
                    out[q["code"]] = q
            except Exception as e:  # noqa: BLE001
                errs.append(str(e))
        missing = [c for c in codes if c not in out]
        if missing:  # 不在上市 → 試上櫃
            try:
                r = s.get(MIS, params={"ex_ch": "|".join(f"otc_{c}.tw" for c in missing), "json": "1",
                                       "delay": "0"}, timeout=10)
                for it in r.json().get("msgArray", []):
                    q = self._parse(it)
                    out[q["code"]] = q
            except Exception as e:  # noqa: BLE001
                errs.append(str(e))
        return {"server_time": time.strftime("%H:%M:%S"), "quotes": out,
                "index": {"taiex": out.pop("t00", None), "otc": out.pop("o00", None)},
                "error": "；".join(errs) or None}


QUOTES = Quotes()

# ---------------------------------------------------------------- 執行選股
RUN = {"running": False, "log": "", "rc": None}


def run_screener(args: list[str]):
    RUN.update(running=True, log="", rc=None)
    p = subprocess.Popen([sys.executable, "-u", str(HERE / "daytrade_screener.py"), *args], cwd=HERE,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in p.stdout:
        RUN["log"] += line
    RUN.update(running=False, rc=p.wait())


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    set_cookie = None

    def _is_local(self) -> bool:
        return self.client_address[0] in ("127.0.0.1", "::1")

    def _authorized(self, q: dict) -> bool:
        """本機一律允許；區網必須帶正確的 key（網址參數或 cookie）。"""
        self.set_cookie = None
        if self._is_local():
            return True
        if not LAN["enabled"]:
            return False
        k = (q.get("key") or [None])[0]
        if k and secrets.compare_digest(k, LAN["key"]):
            self.set_cookie = f"cl_key={k}; Path=/; Max-Age=2592000; SameSite=Strict; HttpOnly"
            return True
        c = http.cookies.SimpleCookie(self.headers.get("Cookie") or "")
        return "cl_key" in c and secrets.compare_digest(c["cl_key"].value, LAN["key"])

    def _send(self, code: int, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        if self.set_cookie:
            self.send_header("Set-Cookie", self.set_cookie)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):  # 安靜一點
        pass

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if not self._authorized(q):
            return self._send(401, "<h3 style='font-family:sans-serif'>需要存取金鑰：請用電腦終端機印出的完整網址（含 ?key=）開啟。</h3>".encode(),
                              "text/html; charset=utf-8")
        try:
            if u.path in ("/", "/index.html"):
                return self._send(200, HTML.read_bytes(), "text/html; charset=utf-8")
            if u.path == "/api/report":
                return self._send(200, load_report((q.get("date") or [None])[0]))
            if u.path == "/api/quotes":
                codes = [c for c in (q.get("codes") or [""])[0].split(",") if re.fullmatch(r"\d{4,6}", c)]
                return self._send(200, QUOTES.fetch(codes[:150]))
            if u.path == "/api/run":
                return self._send(200, RUN)
            if u.path == "/api/lan":
                return self._send(200, {"enabled": LAN["enabled"], "url": LAN["url"],
                                        "qr": LAN["enabled"] and qr_svg("x") is not None})
            if u.path == "/qr.svg" and LAN["enabled"]:
                svg = qr_svg(LAN["url"])
                return self._send(200, svg, "image/svg+xml") if svg else self._send(404, {"error": "no qrcode"})
            return self._send(404, {"error": "not found"})
        except Exception as e:  # noqa: BLE001
            return self._send(500, {"error": str(e)})

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/run":
            if not self._is_local():
                return self._send(403, {"error": "重新選股只能在電腦上執行"})
            if RUN["running"]:
                return self._send(409, {"error": "選股程式執行中"})
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            args = []
            if re.fullmatch(r"\d{8}", str(body.get("date", ""))):
                args += ["--date", body["date"]]
            threading.Thread(target=run_screener, args=(args,), daemon=True).start()
            return self._send(200, {"started": True})
        return self._send(404, {"error": "not found"})


def main():
    ap = argparse.ArgumentParser(description="沖浪儀表板")
    ap.add_argument("--port", type=int, default=8050)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--lan", action="store_true", help="允許同一個 Wi-Fi 的手機連線（需要金鑰）")
    a = ap.parse_args()
    host = "0.0.0.0" if a.lan else "127.0.0.1"
    srv = ThreadingHTTPServer((host, a.port), Handler)
    url = f"http://127.0.0.1:{a.port}"
    print(f"沖浪儀表板（電腦）：{url}   （Ctrl+C 結束）")
    if a.lan:
        LAN.update(enabled=True, key=load_key())
        LAN["url"] = f"http://{lan_ip()}:{a.port}/?key={LAN['key']}"
        print(f"\n📱 手機（同一個 Wi-Fi）：{LAN['url']}")
        print_qr(LAN["url"])
        print("   第一次可能會跳出「允許 Python 接受連入連線」，請按允許。")
        print("   網址含存取金鑰，不要分享給別人。\n")
    if not a.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已關閉")


if __name__ == "__main__":
    main()
