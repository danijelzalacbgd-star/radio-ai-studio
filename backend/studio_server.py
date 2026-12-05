#!/usr/bin/env python3
"""
Radio AI Studio — Local Offline-First HTTP Server & AI Orchestrator (127.0.0.1:8765)
- Zero external web dependencies (Python stdlib ThreadingHTTPServer)
- Strict path confinement for /api/file (only inside D:\Backup_WW4)
- Strict JSON tool-calling to local llama-server (127.0.0.1:8081), zero cloud calls, zero shell
"""
import json
import mimetypes
import os
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

STUDIO_ROOT = Path(r"D:\Backup_WW4\03_Radio_SDR_HackRF\Radio_AI_Studio")
sys.path.insert(0, str(STUDIO_ROOT / "backend"))
import dsp_engine as dsp

CFG = dsp.CFG
SCHEMAS = json.loads((STUDIO_ROOT / "schemas" / "ai_tools_schema.json").read_text(encoding="utf-8"))
CAPABILITIES = json.loads((STUDIO_ROOT / "config" / "capabilities.json").read_text(encoding="utf-8"))
UI_INDEX = STUDIO_ROOT / "ui" / "index.html"
ARCHIVE_ROOT = Path(CFG["paths"]["archive_root"]).resolve()

LLM_PORT = int(os.environ.get("STUDIO_LLM_PORT", CFG["llm_port"]))
LLM_URL = f"http://127.0.0.1:{LLM_PORT}/v1/chat/completions"
LLM_HEALTH = f"http://127.0.0.1:{LLM_PORT}/health"

SYSTEM_PROMPT = """Ti si Radio AI Studio — lokalni offline Windows/SDR inzenjerski asistent na HP OMEN 17 u Beogradu.
Odgovaraj na srpskom jeziku (latinica), ili na engleskom ako korisnik pise na engleskom.
STROGA PRAVILA:
1. Pozivaj ISKLJUCIVO validirane RX/DSP alate iz JSON seme. Nema TX, nema shell-a, nema nagadjanja.
2. Uvek jasno razdvoj: uzivo (HackRF), lokalni_fajl, sinteticki, arhiva i nedovoljno_dokaza.
3. Ako je status 'insufficient_evidence' ili 'waiting_for_device', to reci otvoreno — nikad ne izmisljaj stanicu, tekst, RDS ili satelitski signal.
4. Za mobilne opsege (LTE/NR) prikazi samo OBW i zauzece spektra (kandidat), nikad ne tvrdi standard bez dekodera sinhronizacije.
5. Za LoRa/Meshtastic: chirp je samo kandidat; tekst navedi samo kad decode_meshtastic_file potvrdi CRC.
6. Za svaki rezultat navedi pozvani alat, kljucni mereni podatak i putanju do izlaznog fajla/dokaza.
"""


def check_llm_health():
    try:
        r = requests.get(LLM_HEALTH, timeout=0.35)
        return r.status_code == 200
    except Exception:
        return False


def run_ai_chat(user_message: str, max_rounds: int = 3) -> dict:
    if not check_llm_health():
        return {
            "status": "waiting_for_device",
            "answer": "Lokalni LLM server nije pokrenut na 127.0.0.1:8081. Pokreni Radio AI Studio preko Pokreni_Radio_AI_Studio.bat ili koristi direktne DSP/SDR kontrole u interfejsu.",
            "tool_calls": [],
        }

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_message},
    ]
    tool_calls_log = []
    t0 = time.perf_counter()
    first_s = None
    total_toks = 0

    for _ in range(max_rounds):
        payload = {
            "model": "local",
            "messages": messages,
            "tools": SCHEMAS,
            "tool_choice": "auto",
            "temperature": 0.1,
            "max_tokens": 1024,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        r = requests.post(LLM_URL, json=payload, timeout=int(CFG["llm"]["timeout_s"]))
        r.raise_for_status()
        data = r.json()
        if first_s is None:
            first_s = time.perf_counter() - t0
        total_toks += data.get("usage", {}).get("completion_tokens", 0)
        msg = data["choices"][0]["message"]
        messages.append(msg)
        tcalls = msg.get("tool_calls") or []
        if not tcalls:
            dt = time.perf_counter() - t0
            return {
                "status": "passed",
                "answer": msg.get("content", ""),
                "tool_calls": tool_calls_log,
                "first_response_s": round(first_s, 2),
                "total_s": round(dt, 2),
                "tok_per_s": round(total_toks / max(dt, 0.01), 2),
            }
        for tc in tcalls:
            fn = tc["function"]["name"]
            raw_a = tc["function"].get("arguments", "{}")
            try:
                args = json.loads(raw_a) if isinstance(raw_a, str) else raw_a
            except Exception:
                args = {}
            if fn in dsp.TOOL_DISPATCH:
                try:
                    res = dsp.TOOL_DISPATCH[fn](**(args or {}))
                except Exception as e:
                    res = {"status": "failed", "tool": fn, "error": str(e)}
            else:
                res = {"status": "failed", "error": f"Nedozvoljen alat: {fn}"}
            # Strip large waterfall/ui arrays before feeding back to LLM context
            res_for_llm = {k: v for k, v in res.items() if not k.startswith("ui_")}
            tool_calls_log.append({"tool": fn, "args": args, "result": res_for_llm})
            messages.append({
                "role": "tool",
                "tool_call_id": tc.get("id", "call_1"),
                "name": fn,
                "content": json.dumps(res_for_llm, ensure_ascii=False),
            })

    dt = time.perf_counter() - t0
    return {
        "status": "passed",
        "answer": messages[-1].get("content", ""),
        "tool_calls": tool_calls_log,
        "first_response_s": round(first_s or dt, 2),
        "total_s": round(dt, 2),
        "tok_per_s": round(total_toks / max(dt, 0.01), 2),
    }


class StudioHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Quiet console logging, write to studio log file
        pass

    def _send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            body = UI_INDEX.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/api/ping":
            self._send_json({"ok": True, "utc": dsp.utc_iso()})
            return
        if parsed.path == "/api/status":
            self._send_json({
                "app": CFG["app_name"],
                "version": CFG["version"],
                "offline_only": True,
                "llm_online": check_llm_health(),
                "llm_port": LLM_PORT,
                "default_model": Path(CFG["llm"]["default_model"]).name,
                "hackrf": dsp.device_info(),
                "safety": CFG["hackrf_safety"],
                "capabilities_count": len(CAPABILITIES["capabilities"]),
                "utc": dsp.utc_iso(),
            })
            return
        if parsed.path == "/api/capabilities":
            self._send_json(CAPABILITIES)
            return
        if parsed.path == "/api/file":
            qs = urllib.parse.parse_qs(parsed.query)
            raw_p = (qs.get("path") or [""])[0]
            try:
                p = Path(raw_p).resolve()
                # Strict confinement to D:\Backup_WW4
                if not str(p).lower().startswith(str(ARCHIVE_ROOT).lower()) or not p.is_file():
                    self._send_json({"error": "Forbidden or missing file"}, 403)
                    return
                ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
                data = p.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                self._send_json({"error": str(e)}, 400)
            return
        self._send_json({"error": "Not found"}, 404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        clen = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(clen) if clen > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json({"status": "failed", "error": "Neispravan JSON."}, 400)
            return

        if parsed.path == "/api/tool":
            fn = body.get("tool", "")
            args = body.get("args") or {}
            if fn not in dsp.TOOL_DISPATCH:
                self._send_json({"status": "failed", "error": f"Nepoznat ili nedozvoljen alat: {fn}"}, 400)
                return
            try:
                res = dsp.TOOL_DISPATCH[fn](**args)
                self._send_json(res)
            except Exception as e:
                self._send_json({"status": "failed", "tool": fn, "error": str(e)}, 500)
            return

        if parsed.path == "/api/chat":
            msg = (body.get("message") or "").strip()
            if not msg:
                self._send_json({"status": "waiting_for_input", "error": "Prazna poruka."}, 400)
                return
            try:
                res = run_ai_chat(msg)
                self._send_json(res)
            except Exception as e:
                self._send_json({"status": "failed", "error": str(e)}, 500)
            return

        self._send_json({"error": "Not found"}, 404)


def main():
    host = CFG["host"]
    port = int(os.environ.get("STUDIO_UI_PORT", CFG["ui_port"]))
    srv = ThreadingHTTPServer((host, port), StudioHandler)
    print(f"[Radio AI Studio] Slusam lokalno na http://{host}:{port} (100% offline)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
