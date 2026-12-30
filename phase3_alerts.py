import network
import time
import json
import gc
from machine import Pin, SoftI2C

try:
    import urequests as requests
except ImportError:
    import requests

# --- 1. WI-FI, FIREBASE & TELEGRAM CONFIGURATION ---
WIFI_SSID = "YOUR_2.4GHz_WIFI_NAME"
WIFI_PASSWORD = "YOUR_WIFI_PASSWORD"
FIREBASE_URL = "https://your-project-id-default-rtdb.firebaseio.com"  # No trailing slash

TELEGRAM_BOT_TOKEN = "YOUR_TELEGRAM_BOT_TOKEN"
TELEGRAM_CHAT_ID = "YOUR_TELEGRAM_CHAT_ID"

# --- 2. SAMPLING & 4-DAY RETENTION SETTINGS ---
SAMPLE_INTERVAL = 180       # Check temperature once every 3 minutes (180 seconds)
MAX_HISTORY_SLOTS = 1920    # 20 readings/hr * 24 hr * 4 days = 1,920 slots
ALERT_COOLDOWN = 900        # Repeat reminder every 15 min if risk persists

# --- 3. HARDWARE & CLINICAL SETTINGS ---
SDA_PIN = 21
SCL_PIN = 22
LED_PIN = 2                 # Built-in blue LED on ESP32 DevKit V1

CALIBRATION_SECONDS = 10    # 10s test mode (change to 1800 for 30-min clinical mode)
INFECTION_THRESHOLD = 1.50  # +1.50 C localized rise -> Infection Risk
ISCHEMIA_THRESHOLD = -1.00  # -1.00 C localized drop -> Ischemia Risk
MIN_VALID_TEMP = 10.0       # Rejects 0.0 C loose-wire glitches
MAX_VALID_TEMP = 50.0

led = Pin(LED_PIN, Pin.OUT)
led.value(0)
i2c = SoftI2C(sda=Pin(SDA_PIN), scl=Pin(SCL_PIN), freq=50000)

def connect_wifi():
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if not wlan.isconnected():
        print(f"Connecting to Wi-Fi '{WIFI_SSID}'...")
        wlan.connect(WIFI_SSID, WIFI_PASSWORD)
        timeout = 24
        while not wlan.isconnected() and timeout > 0:
            led.value(not led.value())
            time.sleep(0.5)
            timeout -= 1
    led.value(0)
    if wlan.isconnected():
        print("Wi-Fi Connected! IP:", wlan.ifconfig()[0])
        return True
    print("Wi-Fi Failed! Check password and 2.4 GHz hotspot band.")
    return False

def read_raw_sensor(addr):
    if 0x48 <= addr <= 0x4B:
        data = i2c.readfrom_mem(addr, 0x00, 2)
        raw = (data[0] << 8) | data[1]
        if raw & 0x8000:
            raw -= 65536
        return raw * 0.0078125
    else:
        data = i2c.readfrom_mem(addr, 0x05, 2)
        raw = ((data[0] & 0x1F) << 8) | data[1]
        if raw & 0x1000:
            raw -= 8192
        return raw * 0.0625

def is_valid(temp):
    return MIN_VALID_TEMP <= temp <= MAX_VALID_TEMP

def read_clean_temp(addr):
    valid_vals = []
    for _ in range(3):
        val = read_raw_sensor(addr)
        if is_valid(val):
            valid_vals.append(val)
        time.sleep(0.5)
    if not valid_vals:
        return None
    return sum(valid_vals) / len(valid_vals)

def classify_wound(adj_diff):
    if adj_diff >= INFECTION_THRESHOLD:
        return "INFECTION_RISK"
    elif adj_diff <= ISCHEMIA_THRESHOLD:
        return "ISCHEMIA_RISK"
    return "NORMAL"

def send_telegram_message(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    body = json.dumps({
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text
    })
    headers = {"Content-Type": "application/json"}
    try:
        gc.collect()
        res = requests.post(url, headers=headers, data=body)
        ok = (res.status_code == 200)
        res.close()
        return ok
    except Exception as e:
        print("Telegram send error:", e)
        return False

def fetch_ring_state():
    base = FIREBASE_URL.rstrip("/")
    try:
        gc.collect()
        res = requests.get(f"{base}/bandage/meta.json")
        data = res.json()
        res.close()
        if isinstance(data, dict):
            return int(data.get("next_slot", 0)), int(data.get("seq", 0))
    except Exception:
        pass
    return 0, 0

def push_to_firebase(payload, slot_idx, seq_num):
    base = FIREBASE_URL.rstrip("/")
    body = json.dumps(payload)
    slot_name = f"slot_{slot_idx:04d}"
    next_slot = (slot_idx + 1) % MAX_HISTORY_SLOTS
    meta_body = json.dumps({
        "next_slot": next_slot,
        "seq": seq_num,
        "sample_interval_sec": SAMPLE_INTERVAL,
        "retention_days": 4
    })
    try:
        gc.collect()
        r1 = requests.put(f"{base}/bandage/live.json", data=body)
        r1.close()

        gc.collect()
        r2 = requests.put(f"{base}/bandage/history/{slot_name}.json", data=body)
        r2.close()

        gc.collect()
        r3 = requests.put(f"{base}/bandage/meta.json", data=meta_body)
        r3.close()
        return True, next_slot
    except Exception as e:
        print("Firebase upload error:", e)
        return False, slot_idx

# --- STARTUP SEQUENCE ---
print("=== SMART BANDAGE PHASE 3: CLOUD + TELEGRAM ALERTS ===")
wlan = network.WLAN(network.STA_IF)
wifi_ok = connect_wifi()

found = [a for a in i2c.scan() if (0x18 <= a <= 0x1F) or (0x48 <= a <= 0x4B)]
if not found:
    raise RuntimeError("No sensor detected on D21/D22. Check Sensor 1 wires.")

wound_addr = found[0]
dual_mode = len(found) >= 2
ref_addr = found[1] if dual_mode else None
print("Mode:", "DUAL-SENSOR" if dual_mode else "SINGLE-SENSOR DEV")

print(f"Calibrating for {CALIBRATION_SECONDS}s... keep sensor untouched.")
samples = []
for i in range(CALIBRATION_SECONDS):
    led.value(i % 2)
    t_w = read_raw_sensor(wound_addr)
    if dual_mode:
        t_r = read_raw_sensor(ref_addr)
        if is_valid(t_w) and is_valid(t_r):
            samples.append(t_w - t_r)
    else:
        if is_valid(t_w):
            samples.append(t_w)
    time.sleep(1)

led.value(0)
if not samples:
    raise RuntimeError("Calibration failed: no valid readings received.")

if dual_mode:
    zero_baseline = sum(samples) / len(samples)
    virtual_ref = None
else:
    zero_baseline = 0.0
    virtual_ref = sum(samples) / len(samples)

slot_idx, seq_num = fetch_ring_state() if wifi_ok else (0, 0)
print(f"Calibration Complete | Starting at 4-day slot {slot_idx:04d}/1919")
print("-" * 65)

last_status = "NORMAL"
last_alert_time = 0

# --- CONTINUOUS MONITORING & ALERT LOOP ---
try:
    while True:
        try:
            t_wound = read_clean_temp(wound_addr)
            t_ref = read_clean_temp(ref_addr) if dual_mode else virtual_ref

            if t_wound is None or t_ref is None:
                print('{"warning": "transient_contact_glitch_ignored"}')
            else:
                adj_diff = round((t_wound - t_ref) - zero_baseline, 2)
                status = classify_wound(adj_diff)
                now_sec = time.time()

                # Hardware LED Feedback
                if status in ("INFECTION_RISK", "ISCHEMIA_RISK"):
                    led.value(1)
                else:
                    led.value(0)

                if not wlan.isconnected():
                    wifi_ok = connect_wifi()

                # Telegram Alert Logic (triggers on state change or 15-min cooldown)
                tg_state = "IDLE"
                if wifi_ok:
                    if status in ("INFECTION_RISK", "ISCHEMIA_RISK"):
                        if status != last_status or (now_sec - last_alert_time) >= ALERT_COOLDOWN:
                            alert_msg = (
                                f"SMART BANDAGE ALERT: {status}\n"
                                f"Wound Temp: {round(t_wound, 2)} C\n"
                                f"Baseline Ref: {round(t_ref, 2)} C\n"
                                f"Temp Shift: {adj_diff:+.2f} C\n"
                                f"Action: Inspect dressing and wound site."
                            )
                            if send_telegram_message(alert_msg):
                                last_alert_time = now_sec
                                tg_state = "ALERT_SENT"
                            else:
                                tg_state = "TG_RETRY"
                    elif status == "NORMAL" and last_status in ("INFECTION_RISK", "ISCHEMIA_RISK"):
                        recovery_msg = (
                            f"SMART BANDAGE UPDATE: NORMAL\n"
                            f"Wound temperature returned to baseline ({round(t_wound, 2)} C, shift {adj_diff:+.2f} C)."
                        )
                        if send_telegram_message(recovery_msg):
                            tg_state = "RECOVERY_SENT"

                last_status = status
                seq_num += 1

                payload = {
                    "seq": seq_num,
                    "slot": f"slot_{slot_idx:04d}",
                    "mode": "dual" if dual_mode else "single_dev",
                    "t_wound": round(t_wound, 2),
                    "t_ref": round(t_ref, 2),
                    "adj_diff": adj_diff,
                    "status": status,
                    "telegram": tg_state,
                    "uptime_s": now_sec
                }

                if wifi_ok:
                    ok, slot_idx = push_to_firebase(payload, slot_idx, seq_num)
                    payload["cloud"] = "SYNCED" if ok else "RETRY"
                else:
                    payload["cloud"] = "OFFLINE"

                print(json.dumps(payload))

        except OSError:
            print('{"error": "sensor_disconnected"}')

        print(f"Next check in {SAMPLE_INTERVAL}s...")
        for _ in range(SAMPLE_INTERVAL):
            time.sleep(1)

except KeyboardInterrupt:
    led.value(0)
    print("Monitoring stopped.")
