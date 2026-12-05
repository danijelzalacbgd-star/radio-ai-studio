#!/usr/bin/env python3
"""
Radio AI Studio — Core SDR/DSP/Decoder Backend (20 validiranih AI funkcija)
- Strogo RX-only (AMP=0, Bias-Tee=0, SR 2-8 MS/s, max 60s)
- Svaka funkcija vraca status: passed | failed | insufficient_evidence | waiting_for_device | waiting_for_input
- Koristi postojece verifikovane module iz D:\Backup_WW4 (bez uklanjanja postojece funkcionalnosti)
"""
import hashlib
import json
import os
import subprocess
import sys
import time
import wave
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy import signal

STUDIO_ROOT = Path(r"D:\Backup_WW4\03_Radio_SDR_HackRF\Radio_AI_Studio")
CONFIG_PATH = STUDIO_ROOT / "config" / "studio_config.json"
CFG = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

sys.path.insert(0, r"D:\Backup_WW4\02_Offline_AI\Radio_Asistent")
sys.path.insert(0, r"D:\Backup_WW4\02_Offline_AI\Translator_EN_SR")
sys.path.insert(0, r"D:\Backup_WW4\_tools")

import radio_tools as rt

EVIDENCE_DIR = Path(CFG["paths"]["evidence_dir"])
EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
JOURNAL_FILE = Path(CFG["paths"]["journal_file"])
JOURNAL_FILE.parent.mkdir(parents=True, exist_ok=True)
LAST_CHECK_FILE = Path(CFG["paths"]["last_check_file"])

_TRANSLATOR_CACHE = None


def _get_translator():
    global _TRANSLATOR_CACHE
    if _TRANSLATOR_CACHE is None:
        from translator import OfflineTranslator
        _TRANSLATOR_CACHE = OfflineTranslator()
    return _TRANSLATOR_CACHE


def utc_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_iso():
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


# 1. device_info
def device_info() -> dict:
    r = rt.check_hackrf()
    connected = bool(r.get("device_connected"))
    return {
        "status": "passed" if connected else "waiting_for_device",
        "tool": "device_info",
        "source_type": "uzivo" if connected else "nedovoljno_dokaza",
        "device_connected": connected,
        "command": r.get("command"),
        "exit_code": r.get("exit_code"),
        "stdout": r.get("stdout"),
        "stderr": r.get("stderr"),
        "safety": {"amp": 0, "bias_tee": 0, "rx_only": True, "sr_range_msps": [2, 8]},
        "note": r.get("note"),
    }


# 2. record_iq
def record_iq(
    center_freq_mhz: float,
    sample_rate_mhz: float = 2.0,
    duration_s: float = 10.0,
    lna_gain: int = 16,
    vga_gain: int = 24,
) -> dict:
    dev = device_info()
    if not dev["device_connected"]:
        return {
            "status": "waiting_for_device",
            "tool": "record_iq",
            "source_type": "nedovoljno_dokaza",
            "error": "HackRF One nije prikljucen. Prikljuci uredjaj ili koristi lokalni IQ fajl.",
        }
    sr_mhz = min(max(float(sample_rate_mhz), 2.0), 8.0)
    dur_s = min(max(float(duration_s), 0.5), float(CFG["hackrf_safety"]["max_duration_s"]))
    cf_hz = int(round(float(center_freq_mhz) * 1e6))
    sr_hz = int(round(sr_mhz * 1e6))
    lna = min(max(int(lna_gain) // 8 * 8, 0), 40)
    vga = min(max(int(vga_gain) // 2 * 2, 0), 62)

    num_samples = int(sr_hz * dur_s)
    max_samples = int(CFG["hackrf_safety"]["max_capture_bytes"]) // 2
    if num_samples > max_samples:
        num_samples = max_samples
        dur_s = num_samples / sr_hz

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_iq = EVIDENCE_DIR / f"live_iq_{cf_hz}Hz_{sr_hz}sps_{ts}.cs8"
    cmd = [
        str(rt.HACKRF_TRANSFER),
        "-r", str(out_iq),
        "-f", str(cf_hz),
        "-s", str(sr_hz),
        "-n", str(num_samples),
        "-a", "0",  # AMP strictly OFF
        "-p", "0",  # Bias-Tee strictly OFF
        "-l", str(lna),
        "-g", str(vga),
    ]
    t0 = time.perf_counter()
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=int(dur_s) + 30)
    dt = time.perf_counter() - t0
    ok = (res.returncode == 0 and out_iq.exists() and out_iq.stat().st_size > 0)
    return {
        "status": "passed" if ok else "failed",
        "tool": "record_iq",
        "source_type": "uzivo",
        "command": " ".join(cmd),
        "exit_code": res.returncode,
        "output_file": str(out_iq) if ok else None,
        "bytes": out_iq.stat().st_size if ok else 0,
        "center_freq_mhz": round(cf_hz / 1e6, 4),
        "sample_rate_mhz": round(sr_hz / 1e6, 3),
        "duration_s": round(dur_s, 2),
        "elapsed_s": round(dt, 2),
        "amp": 0,
        "bias_tee": 0,
        "lna_gain": lna,
        "vga_gain": vga,
        "log": ((res.stdout or "") + "\n" + (res.stderr or "")).strip()[-600:],
    }


# 3. spectrum_scan (live or file + waterfall data for Canvas UI + PNG)
def spectrum_scan(
    source: str = "file",
    iq_path: str = "",
    center_freq_mhz: float = 96.0,
    sample_rate_mhz: float = 2.0,
    duration_s: float = 2.0,
    fmt: str = "cs8",
    title: str = "RF Spektar",
) -> dict:
    src_type = "lokalni_fajl"
    cap_info = None
    if source == "live":
        cap = record_iq(center_freq_mhz, sample_rate_mhz, min(float(duration_s), 5.0))
        if cap["status"] != "passed":
            return cap
        iq_path = cap["output_file"]
        src_type = "uzivo"
        cap_info = cap
    elif not iq_path:
        # Default to latest live FM or sample B
        cand = Path(r"D:\Backup_WW4\03_Radio_SDR_HackRF\Logs_Journal\outputs\live_fm953_30s_20261121_211630.cs8")
        if cand.exists():
            iq_path = str(cand)
            center_freq_mhz = 95.55
            sample_rate_mhz = 2.0
            src_type = "arhiva"
        else:
            iq_path = str(rt.SAMPLES_DIR / "sample_B_fm_beograd_96MHz_2Msps.cs8")
            src_type = "sinteticki"

    p = Path(iq_path)
    if not p.exists():
        return {"status": "waiting_for_input", "tool": "spectrum_scan", "error": f"IQ fajl ne postoji: {p}"}

    t0 = time.perf_counter()
    spec = rt.analyze_spectrum(str(p), float(center_freq_mhz), float(sample_rate_mhz), fmt=fmt, title=title, source_type=src_type)
    if not spec.get("ok"):
        return {"status": "failed", "tool": "spectrum_scan", "error": spec.get("error")}

    # Compute compact spectrum trace (256 bins) + waterfall (24 rows x 128 bins) for web UI Canvas
    iq = rt.load_iq(p, fmt=fmt, max_samples=512_000)
    nfft = 256
    f_w, psd_w = signal.welch(iq, fs=float(sample_rate_mhz) * 1e6, nperseg=nfft, return_onesided=False)
    f_w = np.fft.fftshift(f_w)
    psd_w = 10.0 * np.log10(np.maximum(np.fft.fftshift(psd_w), 1e-15))
    freqs_ui = [round(float(center_freq_mhz) + float(x) / 1e6, 4) for x in f_w]
    psd_ui = [round(float(x), 1) for x in psd_w]

    # Waterfall rows
    rows = []
    n_rows = 24
    step = max(128, len(iq) // n_rows)
    win = np.hanning(128)
    for r_i in range(n_rows):
        seg = iq[r_i * step : r_i * step + 128]
        if len(seg) < 128:
            break
        sp = np.fft.fftshift(np.fft.fft(seg * win))
        db = 20.0 * np.log10(np.maximum(np.abs(sp), 1e-9))
        rows.append([round(float(v), 1) for v in db])

    status = "passed" if spec["verdict"] == "SIGNAL_DETECTED" else "insufficient_evidence"
    spec.update({
        "status": status,
        "tool": "spectrum_scan",
        "source_type": src_type,
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "ui_freqs_mhz": freqs_ui,
        "ui_psd_db": psd_ui,
        "ui_waterfall": rows,
        "capture_info": cap_info,
    })
    return spec


# 4. demodulate_fm (WFM / NFM, 50 us EU de-emphasis, 16 kHz mono WAV)
def demodulate_fm(
    iq_path: str,
    target_freq_mhz: float = 95.3,
    offset_khz: float = 250.0,
    sample_rate_mhz: float = 2.0,
    mode: str = "WFM",
) -> dict:
    p = Path(iq_path)
    if not p.exists():
        return {"status": "waiting_for_input", "tool": "demodulate_fm", "error": f"IQ fajl ne postoji: {p}"}

    t0 = time.perf_counter()
    sr_iq = int(round(float(sample_rate_mhz) * 1e6))
    offset_hz = float(offset_khz) * 1000.0
    dec1 = max(1, sr_iq // 250_000)
    sr_mpx = sr_iq // dec1
    sr_audio = 16000
    bw_rf = 110_000 if mode.upper() == "WFM" else 12_500

    b_rf, a_rf = signal.butter(5, min(bw_rf / (sr_iq / 2), 0.9), btype="low")
    b_aud, a_aud = signal.butter(5, 7_200 / (sr_mpx / 2), btype="low")
    fc_de = 1.0 / (2.0 * np.pi * 50e-6)
    x_de = np.exp(-2.0 * np.pi * fc_de / sr_audio)
    b_de, a_de = [1.0 - x_de], [1.0, -x_de]

    audio_chunks = []
    sample_idx = 0
    chunk_n = sr_iq  # 1s chunks
    with p.open("rb") as f:
        while sample_idx < sr_iq * 60:
            raw = np.fromfile(f, dtype=np.int8, count=chunk_n * 2)
            if len(raw) < 4096:
                break
            iq = (raw[0::2].astype(np.float32) + 1j * raw[1::2].astype(np.float32)) / 128.0
            iq -= np.mean(iq)
            n = np.arange(sample_idx, sample_idx + len(iq), dtype=np.float64)
            sample_idx += len(iq)
            if abs(offset_hz) > 1.0:
                iq = iq * np.exp(1j * 2.0 * np.pi * (offset_hz / sr_iq) * n).astype(np.complex64)
            iq_f = signal.lfilter(b_rf, a_rf, iq)[::dec1]
            mpx = np.angle(iq_f[1:] * np.conj(iq_f[:-1])).astype(np.float32)
            aud_f = signal.lfilter(b_aud, a_aud, mpx)
            aud_16k = signal.resample_poly(aud_f, sr_audio // 1000, sr_mpx // 1000)
            audio_chunks.append(aud_16k)

    audio = np.concatenate(audio_chunks)
    if mode.upper() == "WFM":
        audio = signal.lfilter(b_de, a_de, audio)
    audio -= np.mean(audio)
    audio_norm = audio / (np.max(np.abs(audio)) + 1e-9) * 0.85
    rms_db = float(20.0 * np.log10(np.sqrt(np.mean(audio_norm ** 2)) + 1e-9))

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_wav = EVIDENCE_DIR / f"demod_{mode.lower()}_{target_freq_mhz:.3f}MHz_{ts}.wav"
    pcm = np.clip(np.round(audio_norm * 32767.0), -32767, 32767).astype(np.int16)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr_audio)
        wf.writeframes(pcm.tobytes())

    return {
        "status": "passed",
        "tool": "demodulate_fm",
        "source_type": "lokalni_fajl",
        "mode": mode.upper(),
        "input_file": str(p),
        "output_file": str(out_wav),
        "target_freq_mhz": target_freq_mhz,
        "offset_khz": offset_khz,
        "sample_rate_hz": sr_audio,
        "duration_s": round(len(audio) / sr_audio, 2),
        "rms_dbfs": round(rms_db, 2),
        "deemphasis_us": 50 if mode.upper() == "WFM" else 0,
        "elapsed_s": round(time.perf_counter() - t0, 2),
    }


# 5. demodulate_am
def demodulate_am(iq_path: str, offset_khz: float = 0.0, sample_rate_mhz: float = 2.0) -> dict:
    p = Path(iq_path)
    if not p.exists():
        return {"status": "waiting_for_input", "tool": "demodulate_am", "error": f"IQ fajl ne postoji: {p}"}
    t0 = time.perf_counter()
    sr_iq = int(round(float(sample_rate_mhz) * 1e6))
    dec1 = max(1, sr_iq // 64_000)
    sr_bb = sr_iq // dec1
    iq = rt.load_iq(p, fmt="cs8", max_samples=sr_iq * 15)
    if abs(offset_khz) > 0.1:
        n = np.arange(len(iq), dtype=np.float64)
        iq = iq * np.exp(1j * 2.0 * np.pi * (offset_khz * 1000.0 / sr_iq) * n).astype(np.complex64)
    b, a = signal.butter(4, min(6000.0 / (sr_iq / 2), 0.9), btype="low")
    iq_f = signal.lfilter(b, a, iq)[::dec1]
    env = np.abs(iq_f)
    env -= np.mean(env)
    aud = signal.resample_poly(env, 16, max(1, sr_bb // 1000))
    aud = aud / (np.max(np.abs(aud)) + 1e-9) * 0.85
    out_wav = EVIDENCE_DIR / f"demod_am_{p.stem}_{datetime.now(timezone.utc).strftime('%H%M%S')}.wav"
    pcm = np.clip(np.round(aud * 32767.0), -32767, 32767).astype(np.int16)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000); wf.writeframes(pcm.tobytes())
    return {
        "status": "passed", "tool": "demodulate_am", "source_type": "lokalni_fajl",
        "mode": "AM", "input_file": str(p), "output_file": str(out_wav),
        "duration_s": round(len(aud) / 16000.0, 2), "elapsed_s": round(time.perf_counter() - t0, 2),
    }


# 6. demodulate_ssb
def demodulate_ssb(iq_path: str, sideband: str = "USB", offset_khz: float = 0.0, sample_rate_mhz: float = 2.0) -> dict:
    p = Path(iq_path)
    if not p.exists():
        return {"status": "waiting_for_input", "tool": "demodulate_ssb", "error": f"IQ fajl ne postoji: {p}"}
    t0 = time.perf_counter()
    sr_iq = int(round(float(sample_rate_mhz) * 1e6))
    dec1 = max(1, sr_iq // 32_000)
    sr_bb = sr_iq // dec1
    iq = rt.load_iq(p, fmt="cs8", max_samples=sr_iq * 15)
    shift_hz = offset_khz * 1000.0 + (1500.0 if sideband.upper() == "USB" else -1500.0)
    n = np.arange(len(iq), dtype=np.float64)
    iq = iq * np.exp(-1j * 2.0 * np.pi * (shift_hz / sr_iq) * n).astype(np.complex64)
    b, a = signal.butter(4, min(1400.0 / (sr_iq / 2), 0.9), btype="low")
    iq_f = signal.lfilter(b, a, iq)[::dec1]
    t_bb = np.arange(len(iq_f)) / sr_bb
    sign = 1.0 if sideband.upper() == "USB" else -1.0
    aud_raw = np.real(iq_f * np.exp(1j * sign * 2.0 * np.pi * 1500.0 * t_bb))
    aud = signal.resample_poly(aud_raw, 16, max(1, sr_bb // 1000))
    aud -= np.mean(aud)
    aud = aud / (np.max(np.abs(aud)) + 1e-9) * 0.85
    out_wav = EVIDENCE_DIR / f"demod_{sideband.lower()}_{p.stem}_{datetime.now(timezone.utc).strftime('%H%M%S')}.wav"
    pcm = np.clip(np.round(aud * 32767.0), -32767, 32767).astype(np.int16)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000); wf.writeframes(pcm.tobytes())
    return {
        "status": "passed", "tool": "demodulate_ssb", "source_type": "lokalni_fajl",
        "mode": sideband.upper(), "input_file": str(p), "output_file": str(out_wav),
        "duration_s": round(len(aud) / 16000.0, 2), "elapsed_s": round(time.perf_counter() - t0, 2),
    }


# 7. decode_rds (pilot-locked IEC 62106 PI/PS/RT)
def decode_rds(iq_path: str, offset_khz: float = 250.0, sample_rate_mhz: float = 2.0, seconds: int = 15) -> dict:
    p = Path(iq_path)
    if not p.exists():
        return {"status": "waiting_for_input", "tool": "decode_rds", "error": f"IQ fajl ne postoji: {p}"}
    t0 = time.perf_counter()
    import decode_rds_live as rds_mod
    rds_mod.SR_IQ = int(round(float(sample_rate_mhz) * 1e6))
    rds_mod.OFFSET_HZ = float(offset_khz) * 1000.0
    rds_mod.DEC1 = max(1, rds_mod.SR_IQ // 250_000)
    rds_mod.SR_MPX = rds_mod.SR_IQ // rds_mod.DEC1
    res = rds_mod.demod_rds_pilot_locked(p, seconds=min(int(seconds), 25))
    dt = time.perf_counter() - t0
    ok = res.get("groups_decoded", 0) > 0 and bool(res.get("pi_hex"))
    out_json = EVIDENCE_DIR / f"rds_{p.stem}_{datetime.now(timezone.utc).strftime('%H%M%S')}.json"
    out_json.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    return {
        "status": "passed" if ok else "insufficient_evidence",
        "tool": "decode_rds",
        "source_type": "lokalni_fajl",
        "input_file": str(p),
        "output_file": str(out_json),
        "elapsed_s": round(dt, 2),
        **res,
        "note": (
            f"Potvrdjen RDS: PI={res.get('pi_hex')}, PS='{res.get('ps_name')}', RT='{res.get('radiotext')}'"
            if ok else "RDS PI/PS/RT nije potvrdjen CRC-10 dekoderom u ovom snimku."
        ),
    }


# 8. transcribe_audio
def transcribe_audio(audio_path: str, language: str = "auto") -> dict:
    r = rt.transcribe_and_translate_broadcast(audio_path, language=language, source_type="lokalni_fajl")
    r["status"] = "passed" if r.get("ok") else "failed"
    r["tool"] = "transcribe_audio"
    return r


# 9 & 10. translate_en_sr / translate_sr_en
def translate_en_sr(text: str) -> dict:
    if not text or not text.strip():
        return {"status": "waiting_for_input", "tool": "translate_en_sr", "error": "Prazan tekst."}
    t0 = time.perf_counter()
    tr = _get_translator()
    pairs = tr.translate_text(text, direction="en-sr", latin=True)
    return {
        "status": "passed", "tool": "translate_en_sr", "source_type": "lokalni_fajl",
        "original": text, "translation_sr_latin": " ".join(p["translation"] for p in pairs),
        "segments": pairs, "elapsed_s": round(time.perf_counter() - t0, 2),
    }


def translate_sr_en(text: str) -> dict:
    if not text or not text.strip():
        return {"status": "waiting_for_input", "tool": "translate_sr_en", "error": "Prazan tekst."}
    t0 = time.perf_counter()
    tr = _get_translator()
    pairs = tr.translate_text(text, direction="sr-en", latin=False)
    return {
        "status": "passed", "tool": "translate_sr_en", "source_type": "lokalni_fajl",
        "original": text, "translation_en": " ".join(p["translation"] for p in pairs),
        "segments": pairs, "elapsed_s": round(time.perf_counter() - t0, 2),
    }


# 11. decode_aprs
def decode_aprs(wav_path: str) -> dict:
    r = rt.decode_aprs_wav(wav_path)
    r["status"] = "passed" if r.get("ok") else "insufficient_evidence"
    r["tool"] = "decode_aprs"
    r["source_type"] = "lokalni_fajl"
    return r


# 12. analyze_lora_candidate
def analyze_lora_candidate(iq_path: str, center_freq_mhz: float = 869.525, sample_rate_mhz: float = 1.0) -> dict:
    r = rt.analyze_lora_meshtastic(iq_path, center_freq_mhz, sample_rate_mhz)
    r["status"] = "passed" if r.get("ok") else "insufficient_evidence"
    r["tool"] = "analyze_lora_candidate"
    return r


# 13. decode_meshtastic_file
def decode_meshtastic_file(packet_path: str) -> dict:
    r = rt.analyze_lora_meshtastic(packet_path)
    r["status"] = "passed" if r.get("crc_verified") else "insufficient_evidence"
    r["tool"] = "decode_meshtastic_file"
    r["source_type"] = "lokalni_fajl"
    return r


# 14. predict_satellite_pass
def predict_satellite_pass(hours_ahead: float = 24.0, min_elevation_deg: float = 15.0) -> dict:
    r = rt.predict_belgrade_passes(hours_ahead=float(hours_ahead), min_elevation_deg=float(min_elevation_deg))
    r["status"] = "passed" if r.get("ok") else "failed"
    r["tool"] = "predict_satellite_pass"
    r["source_type"] = "arhiva"
    return r


# 15. prepare_satdump
def prepare_satdump(satellite_filter: str = "METEOR") -> dict:
    passes = predict_satellite_pass(hours_ahead=24.0, min_elevation_deg=20.0)
    matched = [p for p in passes.get("passes", []) if satellite_filter.upper() in p["satellite"].upper()]
    nxt = matched[0] if matched else None
    return {
        "status": "passed" if nxt else "insufficient_evidence",
        "tool": "prepare_satdump",
        "source_type": "arhiva",
        "next_pass": nxt,
        "recommended_freq_mhz": 137.900,
        "recommended_sr_hz": 2000000,
        "recommended_antenna": "V-dipol (120 deg) ili QFH za 137 MHz na otvorenom",
        "satdump_live_cmd": f'"{CFG["paths"]["satdump_exe"]}" live meteor_m2-x_lrpt "{EVIDENCE_DIR}\\meteor_live" --source hackrf --samplerate 2000000 --frequency 137900000',
        "note": "Za zivi prijem potreban je otvoreni horizont, 137 MHz antena i prikljucen HackRF One. NOAA-15/18/19 su povuceni iz operativne sluzbe.",
    }


# 16. decode_satellite_file
def decode_satellite_file(file_path: str, pipeline: str = "noaa_apt", sample_rate: int = 11025, input_level: str = "audio_wav") -> dict:
    if input_level == "cubesat_ax25":
        r = rt.decode_aprs_wav(file_path)
        r["status"] = "passed" if r.get("ok") else "insufficient_evidence"
        r["tool"] = "decode_satellite_file"
        r["classification"] = "TELEMETRIJA_LETELICE"
        return r
    r = rt.decode_weather_satellite(file_path, pipeline=pipeline, sample_rate=int(sample_rate), baseband_format="wav" if input_level == "audio_wav" else "cs8", input_level=input_level)
    r["status"] = "passed" if r.get("ok") else "failed"
    r["tool"] = "decode_satellite_file"
    r["source_type"] = "lokalni_fajl"
    return r


# 17 & 18. journal_add / journal_query
def journal_add(
    service: str,
    source_type: str,
    summary: str,
    freq_mhz: float = 0.0,
    mode: str = "",
    sample_rate_hz: int = 2000000,
    bandwidth_hz: int = 200000,
    gain: str = "LNA=16,VGA=24",
    amp: int = 0,
    bias_tee: int = 0,
    audio_path: str = "",
    iq_path: str = "",
    png_path: str = "",
    decoder: str = "",
    transcript: str = "",
    translation: str = "",
    confidence: str = "high",
    claim_status: str = "EMITOVANA_TVRDNJA_NEPOTVRDJENA",
) -> dict:
    dedup_id = hashlib.sha256(f"{service}|{freq_mhz}|{summary.strip().lower()}".encode("utf-8")).hexdigest()[:16]
    rec = {
        "id": dedup_id,
        "received_utc": utc_iso(),
        "received_local": local_iso(),
        "service": service,
        "freq_mhz": freq_mhz,
        "mode": mode,
        "sample_rate_hz": sample_rate_hz,
        "bandwidth_hz": bandwidth_hz,
        "gain": gain,
        "amp": amp,
        "bias_tee": bias_tee,
        "source_type": source_type,
        "iq_path": iq_path,
        "audio_path": audio_path,
        "png_path": png_path,
        "decoder": decoder,
        "transcript": transcript,
        "translation": translation,
        "summary": summary,
        "confidence": confidence,
        "claim_status": claim_status,
    }
    with JOURNAL_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return {"status": "passed", "tool": "journal_add", "entry": rec}


def _load_journal():
    entries = []
    if JOURNAL_FILE.exists():
        for ln in JOURNAL_FILE.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                try:
                    entries.append(json.loads(ln))
                except Exception:
                    pass
    seen = set()
    dedup = []
    for e in entries:
        if e.get("id") not in seen:
            seen.add(e.get("id"))
            dedup.append(e)
    return dedup


def journal_query(action: str = "novo") -> dict:
    entries = _load_journal()
    if action == "obrisi_testne_zapise":
        kept = [e for e in entries if e.get("source_type") == "uzivo"]
        removed = len(entries) - len(kept)
        with JOURNAL_FILE.open("w", encoding="utf-8") as f:
            for e in kept:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
        return {"status": "passed", "tool": "journal_query", "action": action, "removed_test_entries": removed, "remaining_live": len(kept)}
    elif action == "novo":
        last_ts = "1970-01-01T00:00:00Z"
        if LAST_CHECK_FILE.exists():
            try:
                last_ts = json.loads(LAST_CHECK_FILE.read_text(encoding="utf-8")).get("last_check_utc", last_ts)
            except Exception:
                pass
        fresh = [e for e in entries if e.get("source_type") == "uzivo" and e.get("received_utc", "") > last_ts]
        LAST_CHECK_FILE.write_text(json.dumps({"last_check_utc": utc_iso()}, indent=2), encoding="utf-8")
        return {
            "status": "passed", "tool": "journal_query", "action": "novo",
            "since_utc": last_ts, "fresh_live_count": len(fresh), "items": fresh,
            "note": "Nema svezih zivih prijema od poslednje provere (probni i arhivski su iskljuceni)." if not fresh else f"Pronadjeno {len(fresh)} novih zivih prijema.",
        }
    elif action == "sta_se_culo":
        return {"status": "passed", "tool": "journal_query", "action": action, "total": len(entries), "items": entries[-25:]}
    elif action == "sta_slusati_sada":
        sat = predict_satellite_pass(6.0, 15.0)
        return {
            "status": "passed", "tool": "journal_query", "action": action,
            "current_utc": utc_iso(),
            "beograd_now": [
                {"servis": "Radio Beograd 1 (RDS D201 / RTS RB 1)", "freq_mhz": 95.3, "mode": "WFM", "napomena": "Potvrdjen zivo (+36.7 dB)"},
                {"servis": "Naxi Radio Beograd", "freq_mhz": 96.9, "mode": "WFM", "napomena": "Potvrdjen zivo (+18.1 dB)"},
                {"servis": "APRS Srbija", "freq_mhz": 144.800, "mode": "NFM 1200bd", "napomena": "Radio-amaterski paketi"},
                {"servis": "R0 Avala repetitor", "freq_mhz": 145.600, "mode": "NFM", "napomena": "CTCSS 123 Hz"},
            ],
            "next_satellites": sat.get("passes", [])[:4],
        }
    elif action == "pusti_original":
        return play_original()
    return {"status": "failed", "tool": "journal_query", "error": f"Nepoznata akcija: {action}"}


# 19. play_original
def play_original(file_path: str = "") -> dict:
    if not file_path:
        entries = _load_journal()
        for e in reversed(entries):
            fp = e.get("audio_path") or e.get("png_path") or e.get("iq_path")
            if fp and Path(fp).exists():
                file_path = fp
                break
    if not file_path:
        # Fallback to latest live WAV
        wavs = sorted(rt.OUT_DIR.glob("live_*.wav"), key=lambda x: x.stat().st_mtime, reverse=True)
        if wavs:
            file_path = str(wavs[0])
    if not file_path or not Path(file_path).exists():
        return {"status": "waiting_for_input", "tool": "play_original", "error": "Nema pronadjenog audio/slike fajla za reprodukciju."}
    return {
        "status": "passed",
        "tool": "play_original",
        "file_path": file_path,
        "filename": Path(file_path).name,
        "media_url": f"/api/file?path={file_path}",
    }


# 20. list_evidence
def list_evidence(limit: int = 25) -> dict:
    files = []
    for folder in [EVIDENCE_DIR, rt.OUT_DIR, rt.SAMPLES_DIR]:
        if folder.exists():
            for p in folder.rglob("*"):
                if p.is_file() and p.suffix.lower() in (".wav", ".png", ".cs8", ".json", ".log"):
                    files.append({
                        "name": p.name,
                        "path": str(p),
                        "ext": p.suffix.lower(),
                        "bytes": p.stat().st_size,
                        "mtime": datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "media_url": f"/api/file?path={p}",
                    })
    files.sort(key=lambda x: x["mtime"], reverse=True)
    return {"status": "passed", "tool": "list_evidence", "count": len(files), "items": files[:int(limit)]}


TOOL_DISPATCH = {
    "device_info": device_info,
    "spectrum_scan": spectrum_scan,
    "record_iq": record_iq,
    "demodulate_fm": demodulate_fm,
    "demodulate_am": demodulate_am,
    "demodulate_ssb": demodulate_ssb,
    "decode_rds": decode_rds,
    "transcribe_audio": transcribe_audio,
    "translate_en_sr": translate_en_sr,
    "translate_sr_en": translate_sr_en,
    "decode_aprs": decode_aprs,
    "analyze_lora_candidate": analyze_lora_candidate,
    "decode_meshtastic_file": decode_meshtastic_file,
    "predict_satellite_pass": predict_satellite_pass,
    "prepare_satdump": prepare_satdump,
    "decode_satellite_file": decode_satellite_file,
    "journal_add": journal_add,
    "journal_query": journal_query,
    "play_original": play_original,
    "list_evidence": list_evidence,
}
