# Radio AI Studio

**100% Offline SDR & Local LLM Workbench** — combining **HackRF One** (strictly RX-only), Python DSP pipelines, Whisper CUDA transcription, NLLB-200 EN↔SR translation, and a local `llama.cpp` tool-calling agent on `127.0.0.1`.

Built and verified on a consumer laptop (**RTX 2060 6 GB VRAM + 32 GB RAM**) with **Qwen3-8B-Q4_K_M** (`20/20` tool selection accuracy) and **Qwen3-4B-Q4_K_M** (~48.5 tok/s battery mode).

---

## HackRF One Hardware Safety Guarantees

- **Strictly RX-only:** No TX functions are exposed to the local LLM or API.
- **RF AMP OFF (`-a 0`) & Bias-Tee OFF (`-p 0`)** enforced as fixed defaults to protect the LNA and external antennas.
- **Sample rate capped at 2–8 MS/s** and capture duration capped at 60 s (`256 MB` max) for stable USB operation.
- Never modifies USB drivers or flashes firmware automatically.

---

## 20 Built-in AI & DSP Tools

### Live RF (HackRF One)
- `device_info` — hardware & firmware check
- `record_iq` — safe RX-only IQ capture (`.cs8`)
- `spectrum_scan (source="live")` — live RF spectrum scan
- `demodulate_fm`, `demodulate_am`, `demodulate_ssb` — software demodulation from captured IQ
- `decode_rds` — live FM RDS decoder (PI / PS / RT per IEC 62106)
- `analyze_lora_candidate` — LoRa/ISM band signal inspection
- `prepare_satdump` — prepares SatDump offline/live decoding runs

### Offline / File & Intelligence Tools
- `spectrum_scan (source="file")` — offline IQ spectrum analysis
- `transcribe_audio` — local `whisper.cpp` CUDA/CPU speech-to-text
- `translate_en_sr` / `translate_sr_en` — offline NLLB-200 English ↔ Serbian translation
- `decode_aprs` — APRS packet decoder (CRC-16)
- `decode_meshtastic_file` — Meshtastic packet decoder (CRC-32)
- `predict_satellite_pass` — offline SGP4 satellite pass prediction from local TLEs
- `decode_satellite_file` — SatDump / CubeSat AX.25 decoding
- `journal_add`, `journal_query`, `play_original`, `list_evidence` — local radio logbook and capture browser

---

## Repository Structure

```text
backend/
  dsp_engine.py          # HackRF RX wrapper, FM/AM/SSB demod, RDS/APRS/Meshtastic/SGP4 DSP
  studio_server.py       # Local HTTP API + llama.cpp tool-calling orchestrator (127.0.0.1:8765)
  verify_studio.py       # 10-point automated verification suite
config/
  studio_config.json     # Paths, safety limits, and local LLM configuration (edit paths for your machine)
  capabilities.json      # Tool capability metadata
schemas/
  ai_tools_schema.json   # OpenAI-compatible function-calling schemas for all 20 tools
ui/
  index.html             # Single-file dark web workbench UI
docs_antene_slike/       # DIY antenna reference diagrams (137 MHz V-dipole, QFH, FM dipole, GP, HF longwire)
docs_rf_slike/           # RF spectrum & propagation visual diagrams
```

---

## Quick Start

1. Edit `config/studio_config.json` to point `llm` and `paths` to your local `llama-server`, `hackrf_transfer`, `whisper-cli`, and GGUF models.
2. Start `llama-server` on `127.0.0.1:8081` with a tool-calling GGUF model (e.g., `Qwen3-8B-Q4_K_M.gguf` or `Qwen3-4B-Q4_K_M.gguf`).
3. Run the studio backend:
   ```bash
   python backend/studio_server.py
   ```
4. Open `http://127.0.0.1:8765` in your browser.
5. Run the automated verification suite:
   ```bash
   python backend/verify_studio.py
   ```

---

## License

MIT License — see [LICENSE](LICENSE).
