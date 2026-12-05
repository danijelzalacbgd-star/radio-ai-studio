====================================================================
   RADIO AI STUDIO — OFFLINE SDR++ & LOCAL LLM
   Lokacija: D:\Backup_WW4\03_Radio_SDR_HackRF\Radio_AI_Studio
   Verzija:  1.0.0 (2026-11-21)
====================================================================

1. POKRETANJE I GASENJE (100% OFFLINE NA 127.0.0.1)
   - Pokretanje (podrazumevano Qwen3-8B-Q4_K_M):
       D:\Backup_WW4\02_Offline_AI\Pokreni_Radio_AI_Studio.bat
   - Pokretanje na bateriji (brzi Qwen3-4B-Q4_K_M, ~48 tok/s):
       D:\Backup_WW4\02_Offline_AI\Pokreni_Radio_AI_Studio.bat fast
   - Gasenje:
       D:\Backup_WW4\02_Offline_AI\STOP_Radio_AI_Studio.bat
   - Automatska verifikacija svih 10 obaveznih provera:
       D:\Backup_WW4\02_Offline_AI\Proveri_Radio_AI_Studio.bat

2. BEZBEDNOST HACKRF ONE
   - RX-only: TX funkcije NISU izlozene lokalnom LLM-u.
   - RF AMP = OFF (-a 0) i Bias-Tee = OFF (-p 0) su fiksni podrazumevani parametri.
   - Sample rate ogranicen na 2-8 MS/s (stabilno uz ostale USB uredjaje na istom kontroleru).
   - Aplikacija NIKAD ne menja USB drajver i NE flesuje firmware automatski.

3. ZIVE vs FAJLNE FUNKCIJE (20 AI ALATA)
   - Uzivo sa HackRF-om: device_info, record_iq, spectrum_scan(source="live"),
     demodulate_fm/am/ssb (nad snimljenim IQ), decode_rds (PI/PS/RT IEC 62106),
     analyze_lora_candidate, prepare_satdump.
   - Iz fajla / offline: spectrum_scan(source="file"), transcribe_audio (Whisper CUDA),
     translate_en_sr / translate_sr_en (NLLB-200 CPU), decode_aprs (CRC-16),
     decode_meshtastic_file (CRC-32), predict_satellite_pass (SGP4 TLE),
     decode_satellite_file (SatDump / CubeSat AX.25), journal_add, journal_query,
     play_original, list_evidence.

4. PODRAZUMEVANI MODEL
   - Qwen3-8B-Q4_K_M (-ngl 28, 8K ctx, ~5 GB VRAM, ~11.75 tok/s, 20/20 tacan izbor alata)
   - Alternativa: Qwen3-4B-Q4_K_M (-ngl 99, 8K ctx, ~4.4 GB VRAM, ~48.5 tok/s)
