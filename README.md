# Smart Bandage — IoT Wound Monitoring System (ESP32)

A MicroPython-based smart bandage prototype that continuously monitors wound temperature against a baseline, detects thermal shifts linked to infection or ischemia, logs a rolling 4-day history to Firebase Realtime Database, sends instant Telegram alerts, and displays live trends in a browser dashboard.

## System Architecture

```text
[MCP9808 / TMP117 Sensor(s)]  --I2C (D21/D22)-->  [ESP32 DevKit V1 (MicroPython)]
                                                      |
                     +--------------------------------+--------------------------------+
                     |                                |                                |
                     v                                v                                v
          [Onboard Blue LED]             [Firebase Realtime DB]              [Telegram Bot API]
         (Local Alert Status)         (3-min Interval, 4-Day Ring)         (Alerts + 15-min Cooldown)
                                                      |
                                                      v
                                          [HTML + Chart.js Dashboard]
                                        (Live View + 1-Click CSV Export)
```

## Project Status

| Phase | Component | File | Status |
| :--- | :--- | :--- | :--- |
| **Phase 1** | Edge sensing, calibration, glitch filter & clinical thresholds | `phase1_edge.py` | Completed & verified |
| **Phase 2** | Wi-Fi sync, 3-minute sampling & 4-day Firebase circular buffer | `phase2_cloud.py` | Completed & verified |
| **Phase 3** | Instant Telegram alerts, 15-min cooldown & recovery updates | `phase3_alerts.py` | Completed & verified |
| **Phase 4** | Live Chart.js web dashboard & 1-click CSV export | `smart_bandage_dashboard.html` | Code ready |
| **Phase 5** | Dual-sensor hardware wiring, battery enclosure & `main.py` auto-boot | — | Planned |

## Clinical Classification Thresholds

| Status | Adjusted Differential (`adj_diff`) | Hardware LED | Telegram Notification |
| :--- | :--- | :--- | :--- |
| **NORMAL** | `-0.99 °C` to `+1.49 °C` | Off | Recovery alert after a prior risk state |
| **INFECTION_RISK** | `>= +1.50 °C` | Solid On | Immediate alert + 15-min reminder cooldown |
| **ISCHEMIA_RISK** | `<= -1.00 °C` | Solid On | Immediate alert + 15-min reminder cooldown |

## Hardware & Wiring

* **Microcontroller:** ESP32 DevKit V1
* **Temperature Sensor(s):** MCP9808 (`0x18`–`0x1F`) or TMP117 (`0x48`–`0x4B`) over I2C
  * `VCC` → `3V3`
  * `GND` → `GND`
  * `SDA` → `GPIO 21`
  * `SCL` → `GPIO 22`
* **Status Indicator:** Onboard blue LED (`GPIO 2`)

Firmware automatically detects whether one sensor is attached (single-sensor dev mode with a virtual calibrated baseline) or two sensors are attached (dual-sensor differential mode: `t_wound - t_ref`).

## Key Software Features

* **Noise & Glitch Protection:** Rejects out-of-range contact glitches outside `10.0 °C`–`50.0 °C`; uses EMA smoothing in Phase 1 and 3-sample averaging (`0.5 s` apart) per check in Phases 2–3.
* **Startup Baseline Calibration:** Zeroes the reference offset at boot (`10 s` test mode; configurable to `1800 s` / 30 min for clinical runs).
* **4-Day Rolling Cloud Retention:** Samples every **3 minutes (`180 s`)** and stores readings in a fixed **1,920-slot circular buffer** (`slot_0000`–`slot_1919`) in Firebase Realtime Database with a reboot-safe pointer under `/bandage/meta`.
* **Standalone Web Dashboard:** Single-file HTML interface (`Chart.js`) featuring live status banners, KPI cards, toggleable differential vs. raw temperature charts, recent telemetry logs, and 1-click CSV export (`smart_bandage_4day_log.csv`).

## Verified Alert Test

During live hardware testing (single-sensor dev mode over 2.4 GHz Wi-Fi), simulated warming triggered the infection alert pipeline end-to-end:

```text
SMART BANDAGE ALERT: INFECTION_RISK
Wound Temp: 27.65 C
Baseline Ref: 25.38 C
Temp Shift: +2.26 C
Action: Inspect dressing and wound site.
```

## Setup Notes

Credentials in this repository have been replaced with placeholders for security. To run the code on your own hardware:

1. Fill in your 2.4 GHz Wi-Fi details, Firebase Realtime Database URL, Telegram Bot Token (via `@BotFather`), and Chat ID at the top of `phase2_cloud.py` or `phase3_alerts.py`.
2. Update `FIREBASE_DB_URL` inside `smart_bandage_dashboard.html`.
3. Flash and run the Python script on an ESP32 running MicroPython using Thonny IDE, then open `smart_bandage_dashboard.html` in a browser.
4. For untethered battery operation (Phase 5), save your configured `phase3_alerts.py` directly to the ESP32 flash as `main.py`.
