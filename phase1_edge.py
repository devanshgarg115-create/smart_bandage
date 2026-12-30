import time
import json
from machine import Pin, SoftI2C

# --- 1. HARDWARE & CLINICAL SETTINGS ---
SDA_PIN = 21
SCL_PIN = 22
LED_PIN = 2                 # Built-in blue LED on ESP32 DevKit V1

SAMPLE_INTERVAL = 2         # Fast 2s edge sampling for real-time lab verification
EMA_ALPHA = 0.25            # Exponential moving average smoothing factor (0 < alpha <= 1)

CALIBRATION_SECONDS = 10    # 10s test mode (change to 1800 for 30-min clinical mode)
INFECTION_THRESHOLD = 1.50  # +1.50 C localized rise -> Infection Risk
ISCHEMIA_THRESHOLD = -1.00  # -1.00 C localized drop -> Ischemia Risk
MIN_VALID_TEMP = 10.0       # Rejects 0.0 C loose-wire glitches
MAX_VALID_TEMP = 50.0

led = Pin(LED_PIN, Pin.OUT)
led.value(0)
i2c = SoftI2C(sda=Pin(SDA_PIN), scl=Pin(SCL_PIN), freq=50000)


def read_raw_sensor(addr):
    if 0x48 <= addr <= 0x4B:
        # TMP117 temperature register (0x00), 0.0078125 C/LSB
        data = i2c.readfrom_mem(addr, 0x00, 2)
        raw = (data[0] << 8) | data[1]
        if raw & 0x8000:
            raw -= 65536
        return raw * 0.0078125
    else:
        # MCP9808 ambient temperature register (0x05), 0.0625 C/LSB
        data = i2c.readfrom_mem(addr, 0x05, 2)
        raw = ((data[0] & 0x1F) << 8) | data[1]
        if raw & 0x1000:
            raw -= 8192
        return raw * 0.0625


def is_valid(temp):
    return MIN_VALID_TEMP <= temp <= MAX_VALID_TEMP


def classify_wound(adj_diff):
    if adj_diff >= INFECTION_THRESHOLD:
        return "INFECTION_RISK"
    elif adj_diff <= ISCHEMIA_THRESHOLD:
        return "ISCHEMIA_RISK"
    return "NORMAL"


# --- STARTUP SEQUENCE ---
print("=== SMART BANDAGE PHASE 1: EDGE SENSING & CALIBRATION ===")
found = [a for a in i2c.scan() if (0x18 <= a <= 0x1F) or (0x48 <= a <= 0x4B)]
if not found:
    raise RuntimeError("No sensor detected on D21/D22. Check Sensor 1 wires.")

wound_addr = found[0]
dual_mode = len(found) >= 2
ref_addr = found[1] if dual_mode else None
print("Detected I2C addresses:", [hex(a) for a in found])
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
    print(f"Calibration Complete | Differential offset: {zero_baseline:+.2f} C")
else:
    zero_baseline = 0.0
    virtual_ref = sum(samples) / len(samples)
    print(f"Calibration Complete | Virtual baseline: {virtual_ref:.2f} C")

print("-" * 65)

ema_diff = None
seq_num = 0

# --- CONTINUOUS EDGE MONITORING LOOP ---
try:
    while True:
        try:
            t_wound = read_raw_sensor(wound_addr)
            t_ref = read_raw_sensor(ref_addr) if dual_mode else virtual_ref

            if not (is_valid(t_wound) and is_valid(t_ref)):
                print('{"warning": "transient_contact_glitch_ignored"}')
            else:
                raw_diff = (t_wound - t_ref) - zero_baseline
                if ema_diff is None:
                    ema_diff = raw_diff
                else:
                    ema_diff = (EMA_ALPHA * raw_diff) + ((1.0 - EMA_ALPHA) * ema_diff)

                adj_diff = round(ema_diff, 2)
                status = classify_wound(adj_diff)

                if status in ("INFECTION_RISK", "ISCHEMIA_RISK"):
                    led.value(1)
                else:
                    led.value(0)

                seq_num += 1
                payload = {
                    "seq": seq_num,
                    "mode": "dual" if dual_mode else "single_dev",
                    "t_wound": round(t_wound, 2),
                    "t_ref": round(t_ref, 2),
                    "adj_diff": adj_diff,
                    "status": status,
                    "uptime_s": time.time(),
                }
                print(json.dumps(payload))

        except OSError:
            print('{"error": "sensor_disconnected"}')

        time.sleep(SAMPLE_INTERVAL)

except KeyboardInterrupt:
    led.value(0)
    print("Edge monitoring stopped.")
