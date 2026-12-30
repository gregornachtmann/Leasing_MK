#!/usr/bin/env python3
"""
Lokaler Live-Such-Server für den E-Auto-Leasing Mehrkosten-Vergleich (Leasing_MK).
Läuft lokal auf http://127.0.0.1:8788, bedient ./public/index.html und aktualisiert
auf Knopfdruck (POST /api/refresh) deals_data.json sowie den eingebetteten Snapshot
in ./public/index.html (und optional in ARTIFACT_HTML_PATH, falls gesetzt).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

HOST = "127.0.0.1"
PORT = int(os.environ.get("PORT", "8788"))

DATA_DIR = Path(__file__).resolve().parent
PUBLIC_HTML = DATA_DIR / "public" / "index.html"
DEALS_JSON = DATA_DIR / "deals_data.json"
ARTIFACT_HTML_ENV = os.environ.get("ARTIFACT_HTML_PATH", "").strip()
ARTIFACT_HTML = Path(ARTIFACT_HTML_ENV) if ARTIFACT_HTML_ENV else None

MARKER_START = "/*__LIVE_SNAPSHOT_START__*/"
MARKER_END = "/*__LIVE_SNAPSHOT_END__*/"

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

_refresh_lock = threading.Lock()
_domain_last_hit: dict[str, float] = {}
_domain_lock = threading.Lock()

MODEL_SOURCES: dict[str, dict[str, Any]] = {
    "leapmotor-b10": {
        "lm_url": "https://www.leasingmarkt.de/leasing-leapmotor-b10",
        "lm_slug": "leapmotor-b10",
        "lm_ref_rate": 321.0,
        "extra_urls": [
            {
                "url": "https://dello-gruppe.de/leapmotor-angebote",
                "label": "Autohaus Dello",
                "pattern": r"B10[^\d]{0,90}(\d{3}(?:,\d{2})?)\s*€",
                "ref_rate": None,
            }
        ],
    },
    "leapmotor-c10": {
        "lm_url": "https://www.leasingmarkt.de/leasing-leapmotor-c10",
        "lm_slug": "leapmotor-c10",
        "lm_ref_rate": 292.59,
        "extra_urls": [],
    },
    "geely-ex5": {
        "lm_url": "https://www.leasingmarkt.de/leasing-geely",
        "lm_slug": "geely-e5",
        "lm_ref_rate": 339.0,
        "extra_urls": [
            {
                "url": "https://www.hahn-gruppe.de/de-de/angebot/fahrzeug/geely/geely-e5-max-plus",
                "label": "Hahn Gruppe MAX+",
                "pattern": r"Monatliche\s+Leasingrate[^\d]{0,30}(\d{3}(?:,\d{2})?)\s*€",
                "ref_rate": 299.0,
            }
        ],
    },
    "hyundai-kona": {
        "lm_url": "https://www.leasingmarkt.de/leasing-hyundai-kona_elektro",
        "lm_slug": "hyundai-kona_elektro",
        "lm_ref_rate": 299.0,
        "extra_urls": [
            {
                "url": "https://www.meinauto.de/hyundai/kona/elektro/",
                "label": "MeinAuto Kona Elektro",
                "pattern": r"ab\s+(\d{3}(?:,\d{2})?)\s*€\s*/\s*Monat",
                "ref_rate": 315.0,
            }
        ],
    },
    "omoda-e5": {
        "lm_url": "https://www.leasingmarkt.de/leasing-omoda",
        "lm_slug": "omoda-5",
        "lm_ref_rate": 302.66,
        "extra_urls": [
            {
                "url": "https://www.carwow.de/omoda/omoda-ev-5/leasing",
                "label": "Carwow Omoda 5 EV",
                "pattern": r"ab\s+(\d{3}(?:,\d{2})?)\s*€\s*(?:/\s*Monat|mtl\.)",
                "ref_rate": 449.0,
            }
        ],
    },
    "byd-seal-u": {
        "lm_url": "https://www.leasingmarkt.de/leasing-byd-seal_u",
        "lm_slug": "byd-seal_u",
        "lm_ref_rate": 476.17,
        "extra_urls": [
            {
                "url": "https://www.meinauto.de/byd/neuwagen/seal/angebote/seal-u",
                "label": "MeinAuto Seal U",
                "pattern": r"ab\s+(\d{3}(?:,\d{2})?)\s*€\s*/\s*Monat",
                "ref_rate": 312.0,
            }
        ],
    },
    "xpeng-g6": {
        "lm_url": "https://www.leasingmarkt.de/leasing-xpeng-g6",
        "lm_slug": "xpeng-g6",
        "lm_ref_rate": 537.46,
        "extra_urls": [
            {
                "url": "https://www.starke-autos.de/detail/xpeng-g6-my26-privatleasing",
                "label": "Autohaus Starke MY26 (0 € Prämie)",
                "pattern": r"Sonderzahlung\s*0\s*€[^€]{0,120}?(\d{3}(?:,\d{2})?)\s*€",
                "ref_rate": 469.0,
            }
        ],
    },
}


def _polite_wait(url: str, min_gap: float = 0.9) -> None:
    domain = urlparse(url).netloc.lower()
    with _domain_lock:
        now = time.monotonic()
        last = _domain_last_hit.get(domain, 0.0)
        gap = min_gap if "leasingmarkt" in domain else 0.35
        wait_for = gap - (now - last)
        if wait_for > 0:
            time.sleep(wait_for)
        _domain_last_hit[domain] = time.monotonic()


def fetch_page(url: str, timeout: int = 8) -> tuple[int, str]:
    _polite_wait(url)
    marker = "\n__HTTP_CODE__:"
    try:
        res = subprocess.run(
            [
                "curl",
                "-sL",
                "--max-time",
                str(timeout),
                "-A",
                USER_AGENT,
                "-w",
                f"{marker}%{{http_code}}",
                url,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        raw = res.stdout or ""
        if marker in raw:
            body, code_str = raw.rsplit(marker, 1)
            code = int(code_str.strip()) if code_str.strip().isdigit() else 0
            return code, body
        return 0, raw
    except Exception:
        return 0, ""


def check_url_status(url: str, timeout: int = 6) -> int:
    _polite_wait(url, min_gap=0.55)
    try:
        res = subprocess.run(
            [
                "curl",
                "-sL",
                "-o",
                "/dev/null",
                "-w",
                "%{http_code}",
                "--max-time",
                str(timeout),
                "-A",
                USER_AGENT,
                url,
            ],
            capture_output=True,
            text=True,
        )
        s = (res.stdout or "").strip()
        return int(s) if s.isdigit() else 0
    except Exception:
        return 0


def parse_de_float(s: str) -> float | None:
    cleaned = s.strip().replace(".", "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return None


def strip_html(html: str) -> str:
    txt = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = txt.replace("&nbsp;", " ").replace("&amp;", "&").replace("&#185;", "")
    return re.sub(r"\s+", " ", txt).strip()


def load_snapshot_from_html(path: Path) -> dict[str, Any]:
    html = path.read_text(encoding="utf-8")
    i = html.find(MARKER_START)
    j = html.find(MARKER_END)
    if i == -1 or j == -1 or j <= i:
        raise RuntimeError(f"Snapshot-Marker in {path} nicht gefunden.")
    block = html[i + len(MARKER_START) : j].strip()
    m = re.search(r"const\s+LIVE_SNAPSHOT\s*=\s*(\{.*\})\s*;?\s*$", block, flags=re.S)
    if not m:
        raise RuntimeError("LIVE_SNAPSHOT JSON konnte nicht extrahiert werden.")
    return json.loads(m.group(1))


def load_current_snapshot() -> dict[str, Any]:
    if DEALS_JSON.exists():
        try:
            data = json.loads(DEALS_JSON.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("cars"), list):
                return data
        except Exception:
            pass
    if PUBLIC_HTML.exists():
        return load_snapshot_from_html(PUBLIC_HTML)
    if ARTIFACT_HTML and ARTIFACT_HTML.exists():
        return load_snapshot_from_html(ARTIFACT_HTML)
    raise RuntimeError("Keine initiale Datenquelle gefunden.")


def _write_snapshot_to_html(path: Path, snapshot: dict[str, Any]) -> None:
    if not path.exists():
        return
    html = path.read_text(encoding="utf-8")
    i = html.find(MARKER_START)
    j = html.find(MARKER_END)
    if i != -1 and j != -1 and j > i:
        payload_js = json.dumps(snapshot, ensure_ascii=False, indent=2)
        replacement = (
            f"{MARKER_START}\n"
            f"      const LIVE_SNAPSHOT = {payload_js};\n"
            f"      {MARKER_END}"
        )
        new_html = html[:i] + replacement + html[j + len(MARKER_END) :]
        tmp = path.with_suffix(".html.tmp")
        tmp.write_text(new_html, encoding="utf-8")
        os.replace(tmp, path)


def save_snapshot(snapshot: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DEALS_JSON.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    _write_snapshot_to_html(PUBLIC_HTML, snapshot)
    if ARTIFACT_HTML:
        _write_snapshot_to_html(ARTIFACT_HTML, snapshot)


def _extract_lm_info(html: str, slug: str) -> dict[str, Any]:
    txt = strip_html(html)
    count = None
    m_cnt = re.search(r"Jetzt\s+(\d+)\s+Leasing\s+Angebote", txt, flags=re.I)
    if m_cnt:
        count = int(m_cnt.group(1))

    low_rate = None
    m_low = re.search(r"Niedrigste\s+Leasingrate\s+([\d\.]+,\d{2})\s*€", txt, flags=re.I)
    if not m_low:
        m_low = re.search(r"zwischen\s+([\d\.]+,\d{2})\s*€\s+und", txt, flags=re.I)
    if m_low:
        low_rate = parse_de_float(m_low.group(1))

    pattern = rf"/leasing/pkw/{re.escape(slug)}/\d+"
    links = list(dict.fromkeys("https://www.leasingmarkt.de" + lnk for lnk in re.findall(pattern, html)))
    return {"count": count, "low_rate": low_rate, "links": links}


def refresh_deals() -> dict[str, Any]:
    snapshot = load_current_snapshot()
    now = datetime.now()
    ts_full = now.strftime("%d.%m.%Y, %H:%M Uhr")
    ts_short = now.strftime("%d.%m., %H:%M")

    cars: list[dict[str, Any]] = snapshot.get("cars", [])
    changes: list[str] = []
    sources_checked = 0
    sources_ok = 0
    deals_checked = 0
    deals_alive = 0
    deals_removed = 0
    deals_added = 0
    total_online_lm = 0

    for car in cars:
        car_id = car.get("id")
        if car_id == "custom" or car_id not in MODEL_SOURCES:
            continue

        cfg = MODEL_SOURCES[car_id]
        if "origRate36" not in car:
            car["origRate36"] = car.get("rate36")
        if "origRate48" not in car:
            car["origRate48"] = car.get("rate48")

        status_parts: list[str] = []
        observed_delta: float | None = None
        new_lm_links: list[str] = []

        lm_url = cfg.get("lm_url")
        if lm_url:
            sources_checked += 1
            code, html = fetch_page(lm_url, timeout=8)
            if code == 200 and len(html) > 2000:
                info = _extract_lm_info(html, cfg["lm_slug"])
                if info["count"] is not None or info["links"] or info["low_rate"] is not None:
                    sources_ok += 1
                    new_lm_links = info["links"]
                    cnt = info["count"] if info["count"] is not None else len(info["links"])
                    total_online_lm += cnt
                    if info["low_rate"] is not None:
                        status_parts.append(f"{cnt} Deals (ab {info['low_rate']:.0f} € Basis)".replace(".", ","))
                        ref = cfg.get("lm_ref_rate")
                        if ref and car_id in ("leapmotor-b10", "leapmotor-c10"):
                            diff = info["low_rate"] - float(ref)
                            if abs(diff) >= 2.0 and abs(diff) <= 45.0:
                                observed_delta = diff
                    else:
                        status_parts.append(f"{cnt} Deals online")
                else:
                    status_parts.append("LM gedrosselt – Stand behalten")
            else:
                status_parts.append("LM aktuell nicht abrufbar")

        for extra in cfg.get("extra_urls", []):
            sources_checked += 1
            code, html = fetch_page(extra["url"], timeout=8)
            if code == 200 and len(html) > 1000:
                sources_ok += 1
                txt = strip_html(html)
                m = re.search(extra["pattern"], txt, flags=re.I)
                if m:
                    rate_val = parse_de_float(m.group(1))
                    if rate_val and 180.0 <= rate_val <= 900.0:
                        status_parts.append(f"{extra['label']}: {rate_val:.0f} €")
                        ref = extra.get("ref_rate")
                        if ref is not None and observed_delta is None:
                            diff = rate_val - float(ref)
                            if abs(diff) >= 2.0 and abs(diff) <= 45.0:
                                observed_delta = diff
                else:
                    status_parts.append(f"{extra['label']} erreichbar")

        current_deals = list(car.get("analyzedDeals", []))
        kept_deals: list[dict[str, Any]] = []
        existing_urls = set()

        for d in current_deals:
            u = d.get("url", "")
            deals_checked += 1
            code = check_url_status(u, timeout=6)
            if code in (404, 410):
                deals_removed += 1
                changes.append(f"{car['name']}: abgelaufenes Inserat entfernt ({u.rsplit('/', 1)[-1]})")
                continue
            if code == 200:
                deals_alive += 1
                d = dict(d)
                d["verifiedAt"] = now.strftime("%H:%M")
                kept_deals.append(d)
                existing_urls.add(u)
            else:
                d = dict(d)
                kept_deals.append(d)
                existing_urls.add(u)

        if len(kept_deals) < len(current_deals) and new_lm_links:
            for cand in new_lm_links:
                if cand not in existing_urls:
                    deal_id = cand.rsplit("/", 1)[-1]
                    kept_deals.insert(
                        0,
                        {
                            "title": f"LeasingMarkt – Neues Live-Inserat #{deal_id}",
                            "terms": "Gerade live auf der Modellseite gefunden – Laufleistung (20.000 km) & Ausstattung direkt im Inserat prüfen.",
                            "url": cand,
                            "verifiedAt": now.strftime("%H:%M"),
                        },
                    )
                    existing_urls.add(cand)
                    deals_added += 1
                    changes.append(f"{car['name']}: neues Inserat #{deal_id} verlinkt")
                    if len(kept_deals) >= len(current_deals):
                        break

        car["analyzedDeals"] = kept_deals

        if observed_delta is not None:
            new_r48 = round(float(car["origRate48"]) + observed_delta)
            new_r36 = round(float(car["origRate36"]) + observed_delta)
            if new_r48 != car.get("rate48"):
                old_r48 = car.get("rate48")
                car["rate48"] = new_r48
                car["rate36"] = new_r36
                changes.append(f"{car['name']}: Rate 48M/20 tkm angepasst ({old_r48} € → {new_r48} €)")

        car["liveStatus"] = f"Geprüft {ts_short}" + (" · " + " · ".join(status_parts) if status_parts else " · Letzter geprüfter Stand")

    snapshot["meta"] = {
        "lastUpdated": ts_full,
        "lastUpdatedIso": now.isoformat(timespec="seconds"),
        "sourcesChecked": sources_checked,
        "sourcesOk": sources_ok,
        "dealsChecked": deals_checked,
        "dealsAlive": deals_alive,
        "dealsRemoved": deals_removed,
        "dealsAdded": deals_added,
        "totalOnlineLm": total_online_lm,
        "changes": changes,
    }

    save_snapshot(snapshot)
    return snapshot


class LeasingHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write(f"[{datetime.now().strftime('%H:%M:%S')}] {fmt % args}\n")

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Cache-Control", "no-store")

    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            target = PUBLIC_HTML if PUBLIC_HTML.exists() else ARTIFACT_HTML
            if not target or not target.exists():
                self._send_json(404, {"ok": False, "error": "Dashboard HTML nicht gefunden"})
                return
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/api/health":
            self._send_json(200, {"ok": True, "service": "leasing-mk-refresh", "port": PORT})
            return

        if path == "/api/deals":
            try:
                snap = load_current_snapshot()
                self._send_json(200, {"ok": True, **snap})
            except Exception as ex:
                self._send_json(500, {"ok": False, "error": str(ex)})
            return

        self._send_json(404, {"ok": False, "error": "Unbekannter Pfad"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/refresh":
            if not _refresh_lock.acquire(blocking=False):
                self._send_json(409, {"ok": False, "error": "Eine Live-Suche läuft bereits. Bitte kurz warten."})
                return
            try:
                snap = refresh_deals()
                self._send_json(200, {"ok": True, **snap})
            except Exception as ex:
                self._send_json(500, {"ok": False, "error": str(ex)})
            finally:
                _refresh_lock.release()
            return

        self._send_json(404, {"ok": False, "error": "Unbekannter Endpunkt"})


def main() -> None:
    if "--refresh-once" in sys.argv:
        snap = refresh_deals()
        print(json.dumps(snap.get("meta", {}), ensure_ascii=False, indent=2))
        return

    server = ThreadingHTTPServer((HOST, PORT), LeasingHandler)
    server.allow_reuse_address = True
    print(f"Leasing_MK Live-Such-Server läuft auf http://{HOST}:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Server beendet.", flush=True)
        server.server_close()


if __name__ == "__main__":
    main()
