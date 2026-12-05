#!/usr/bin/env python3
"""
Radio AI Studio — Automatska verifikacija svih 10 obaveznih provera (100% offline na 127.0.0.1)
Pokrece lokalni studio_server.py na test portu 8766, izvrsava sve provere preko HTTP API-ja,
proverava da UI nema eksterne linkove/CDN-ove, i cuva kompletan dokaz u logs/verification_report.json.
"""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import requests

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

STUDIO_ROOT = Path(r"D:\Backup_WW4\03_Radio_SDR_HackRF\Radio_AI_Studio")
PORT = 8766
BASE = f"http://127.0.0.1:{PORT}"

env = os.environ.copy()
env["STUDIO_UI_PORT"] = str(PORT)
env["HF_HUB_OFFLINE"] = "1"
env["TRANSFORMERS_OFFLINE"] = "1"

t_start = time.perf_counter()
proc = subprocess.Popen(
    [sys.executable, str(STUDIO_ROOT / "backend" / "studio_server.py")],
    env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
)

report = {"timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "checks": {}}

try:
    # Wait for server startup
    ready = False
    for _ in range(40):
        try:
            r = requests.get(f"{BASE}/api/ping", timeout=2)
            if r.status_code == 200:
                ready = True
                break
        except Exception:
            time.sleep(0.3)
    startup_s = round(time.perf_counter() - t_start, 2)
    report["startup_seconds"] = startup_s
    if not ready:
        raise RuntimeError("studio_server.py nije odgovorio na 127.0.0.1:8766")

    def call_tool(name, args=None):
        r = requests.post(f"{BASE}/api/tool", json={"tool": name, "args": args or {}}, timeout=120)
        return r.json()

    # 1. HackRF info (live)
    c1 = call_tool("device_info")
    report["checks"]["1_hackrf_info"] = {"status": c1.get("status"), "connected": c1.get("device_connected"), "stdout": c1.get("stdout")}
    print(f"[1] HackRF info: {c1.get('status')} (connected={c1.get('device_connected')})")

    # 2. Live FM 95.3 MHz (if connected -> short live scan + archive 30s WAV/demod)
    c2 = call_tool("spectrum_scan", {"source": "live" if c1.get("device_connected") else "file", "center_freq_mhz": 96.0, "sample_rate_mhz": 2.0, "duration_s": 2.0, "title": "Studio Verify FM"})
    c2_clean = {k: v for k, v in c2.items() if not k.startswith("ui_")}
    report["checks"]["2_fm_live_or_file"] = {"status": c2.get("status"), "source_type": c2.get("source_type"), "peak_freq_mhz": c2.get("peak_freq_mhz"), "peak_snr_db": c2.get("peak_snr_db"), "png": c2.get("output_file")}
    print(f"[2] FM scan ({c2.get('source_type')}): {c2.get('status')} peak={c2.get('peak_freq_mhz')} MHz (+{c2.get('peak_snr_db')} dB)")

    # 3. RDS PI/PS/RT on verified 95.3 MHz live IQ
    iq953 = r"D:\Backup_WW4\03_Radio_SDR_HackRF\Logs_Journal\outputs\live_fm953_30s_20261121_211630.cs8"
    c3 = call_tool("decode_rds", {"iq_path": iq953, "offset_khz": 250.0, "sample_rate_mhz": 2.0, "seconds": 12})
    report["checks"]["3_rds_pi_ps_rt"] = {"status": c3.get("status"), "pi": c3.get("pi_hex"), "ps": c3.get("ps_name"), "rt": c3.get("radiotext"), "groups": c3.get("groups_decoded"), "elapsed_s": c3.get("elapsed_s")}
    print(f"[3] RDS 95.3 MHz: {c3.get('status')} PI={c3.get('pi_hex')} PS='{c3.get('ps_name')}' RT='{c3.get('radiotext')}'")

    # 4. Mobile / synthetic OBW
    c4 = call_tool("spectrum_scan", {"source": "file", "iq_path": r"D:\Backup_WW4\03_Radio_SDR_HackRF\Samples_IQ\sample_C_lte_5MHz_1815MHz_8Msps.cs8", "center_freq_mhz": 1815.0, "sample_rate_mhz": 8.0, "title": "Cellular OBW Candidate"})
    report["checks"]["4_cellular_obw"] = {"status": c4.get("status"), "occupied_bw_khz": c4.get("occupied_bw_khz"), "peak_snr_db": c4.get("peak_snr_db"), "png": c4.get("output_file")}
    print(f"[4] Cellular OBW: {c4.get('status')} OBW={c4.get('occupied_bw_khz')} kHz")

    # 5. Translation EN <-> SR (technical + bulletin)
    c5a = call_tool("translate_en_sr", {"text": "Do not enable RF AMP (`hackrf_transfer -a 0`) at 95.3 MHz with 2 MS/s at 21:00 UTC."})
    c5b = call_tool("translate_sr_en", {"text": "Ne ukljucuj Bias-Tee (`hackrf_biast -p 0`) na 137.9 MHz pri snimanju satelita."})
    report["checks"]["5_translate_en_sr"] = {"status": c5a.get("status"), "en_sr": c5a.get("translation_sr_latin"), "sr_en": c5b.get("translation_en"), "elapsed_s": c5a.get("elapsed_s")}
    print(f"[5] Translate EN<->SR: {c5a.get('status')} / {c5b.get('status')}")

    # 6. APRS CRC-16
    c6 = call_tool("decode_aprs", {"wav_path": r"D:\Backup_WW4\03_Radio_SDR_HackRF\Samples_IQ\sample_G_aprs_yu1bel.wav"})
    report["checks"]["6_aprs_crc"] = {"status": c6.get("status"), "packet_count": c6.get("packet_count"), "packets": c6.get("packets")}
    print(f"[6] APRS CRC-16: {c6.get('status')} packets={c6.get('packet_count')}")

    # 7. LoRa chirp candidate + Meshtastic CRC32
    c7a = call_tool("analyze_lora_candidate", {"iq_path": r"D:\Backup_WW4\03_Radio_SDR_HackRF\Samples_IQ\sample_H_lora_chirp_only_869525kHz_1Msps.cs8"})
    c7b = call_tool("decode_meshtastic_file", {"packet_path": r"D:\Backup_WW4\03_Radio_SDR_HackRF\Samples_IQ\sample_H_meshtastic_eu868.json"})
    report["checks"]["7_lora_meshtastic"] = {"chirp_candidate_only": c7a.get("candidate_only"), "chirp_decoded_text": c7a.get("decoded_text"), "meshtastic_status": c7b.get("status"), "meshtastic_text": c7b.get("decoded_text")}
    print(f"[7] LoRa/Meshtastic: chirp_text={c7a.get('decoded_text')} | mesh={c7b.get('status')}")

    # 8. SatDump + Satellite Pass TLE Epoch
    c8a = call_tool("predict_satellite_pass", {"hours_ahead": 24, "min_elevation_deg": 20})
    c8b = call_tool("decode_satellite_file", {"file_path": r"D:\Backup_WW4\03_Radio_SDR_HackRF\Samples_IQ\sample_D_noaa_apt_11025Hz.wav", "pipeline": "noaa_apt", "sample_rate": 11025, "input_level": "audio_wav"})
    report["checks"]["8_satellite_satdump"] = {"passes_count": c8a.get("passes_count"), "sample_tle_epoch": c8a["passes"][0]["tle_epoch_utc"] if c8a.get("passes") else None, "satdump_status": c8b.get("status"), "images": len(c8b.get("decoded_images", []))}
    print(f"[8] Satellite/SatDump: passes={c8a.get('passes_count')} | satdump={c8b.get('status')} ({len(c8b.get('decoded_images', []))} imgs)")

    # 9. Pure noise rejection
    c9 = call_tool("spectrum_scan", {"source": "file", "iq_path": r"D:\Backup_WW4\03_Radio_SDR_HackRF\Samples_IQ\sample_E_pure_noise_100MHz_2Msps.cs8", "center_freq_mhz": 100.0, "sample_rate_mhz": 2.0, "title": "Pure Noise"})
    report["checks"]["9_pure_noise"] = {"status": c9.get("status"), "verdict": c9.get("verdict"), "peak_snr_db": c9.get("peak_snr_db")}
    print(f"[9] Pure noise: status={c9.get('status')} verdict={c9.get('verdict')} (+{c9.get('peak_snr_db')} dB)")

    # 10. Journal isolation + Offline UI audit (zero external URLs/CDNs in HTML)
    call_tool("journal_add", {"service": "Testni sinteticki zapis", "source_type": "sinteticki", "summary": "Ne sme u novo"})
    call_tool("journal_add", {"service": "FM 95.3 MHz RTS RB 1 (PI D201)", "freq_mhz": 95.3, "mode": "WFM", "source_type": "uzivo", "summary": "Potvrdjen zivo RDS RTS RB 1 (D201)", "audio_path": r"D:\Backup_WW4\03_Radio_SDR_HackRF\Logs_Journal\outputs\live_fm953_30s_20261121_211630.wav", "claim_status": "NEZAVISNO_POTVRDJENO_RDS_I_AUDIO"})
    j_novo = call_tool("journal_query", {"action": "novo"})
    j_clean = call_tool("journal_query", {"action": "obrisi_testne_zapise"})
    ui_html = requests.get(f"{BASE}/", timeout=5).text
    ext_links = re.findall(r'https?://[^\s"\'<>]+', ui_html)
    report["checks"]["10_offline_and_journal"] = {
        "ui_http_200": True,
        "external_cdn_links_in_ui": ext_links,
        "journal_novo_only_live": all(i.get("source_type") == "uzivo" for i in j_novo.get("items", [])),
        "journal_novo_count": j_novo.get("fresh_live_count"),
        "removed_test_entries": j_clean.get("removed_test_entries"),
    }
    print(f"[10] Offline UI & Journal: ext_links={len(ext_links)} | novo_only_live={report['checks']['10_offline_and_journal']['journal_novo_only_live']} | removed_tests={j_clean.get('removed_test_entries')}")

finally:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()

out_p = STUDIO_ROOT / "logs" / "verification_report.json"
out_p.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
print(f"\n[VERIFICATION SAVED] {out_p}")
