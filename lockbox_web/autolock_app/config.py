"""
Constants, the Settings dataclass, and per-machine save/load of settings.

Settings are editable live from the web page and saved as JSON on the Pi
running the service, so every Pi keeps its own values between runs. Default
location: ~/.config/autolock_gui/settings.json (the folder name dates from
the archived Tk GUI and is kept so existing settings carry over), overridable
with the AUTOLOCK_SETTINGS_PATH environment variable.
"""

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

# --------------------------------------------------------------------------
# Hardware constants
# --------------------------------------------------------------------------
VDD_VOLTAGE = 5.0   # Supply voltage feeding the MCP4728 (raw DAC full scale)
ADS_GAIN = 1         # 1 -> +/-4.096V input range; use 2/3 for +/-6.144V

# Channel A shift/amplify circuit: V_physical = V_DAC * GAIN + OFFSET.
# The circuit inverts, so the gain is negative: V_physical = 9.78 - 3.826 * V_DAC
# (raw DAC 0..5 V gives physical +9.78..-9.35 V).
DAC_SHIFT_GAIN = -3.826
DAC_SHIFT_OFFSET = 9.78

# Channels B, C, D: fixed raw DAC volts, not physical-converted, not user-adjustable
DAC_HIGH_VOLTAGE = 4.0
DAC_LOW_VOLTAGE = 0.0

# --------------------------------------------------------------------------
# MQTT
# --------------------------------------------------------------------------
# Monitoring readings go to <prefix>/<hostname>/<lockbox name> (telemetry.mqtt_topic).
# Scan points are not logged.
MQTT_TOPIC_PREFIX = "experiment/sensor"

# --------------------------------------------------------------------------
# Settings file location
# --------------------------------------------------------------------------
SETTINGS_PATH = Path(os.environ.get(
    "AUTOLOCK_SETTINGS_PATH",
    Path.home() / ".config" / "autolock_gui" / "settings.json",
))


# --------------------------------------------------------------------------
# Settings (editable live from the web page; plain attributes, no extra lock -
# the GIL makes simple read/write of these safe enough between threads)
# --------------------------------------------------------------------------
@dataclass
class Settings:
    # --- Identity (edited from the page header, not the Settings tab) ---
    DEVICE_NAME: str = ""

    # --- Calibration ---
    # Physical volts; see channels.py. Read offsets are added to the converted reading;
    # CONTROL_OUT_OFFSET = actual control out - requested (measured with it at 0).
    ERROR_READ_OFFSET: float = 0.0
    SLOW_OUTPUT_READ_OFFSET: float = 0.0
    FAST_OUTPUT_READ_OFFSET: float = 0.0
    CONTROL_OUT_OFFSET: float = 0.0

    # --- Safe range parameters ---
    SLOW_OUTPUT_SAFE_MIN: float = -10.0
    SLOW_OUTPUT_SAFE_MAX: float = 10.0
    FAST_OUTPUT_SAFE_MIN: float = -10.0
    FAST_OUTPUT_SAFE_MAX: float = 10.0
    DC_ERR_SAFE_MIN: float = 1.0
    DC_ERR_SAFE_MAX: float = 3.0

    # --- Scan parameters ---
    SCAN_MIN_VOLTAGE: float = 0.0    # control out, PHYSICAL volts
    SCAN_MAX_VOLTAGE: float = 4.0    # control out, PHYSICAL volts
    ADAPTIVE_SCAN: bool = True       # vary point spacing with how fast the signal changes
    SCAN_MAX_STEP: float = 0.04      # adaptive: largest step, PHYSICAL volts - keep it below the
                                     # width of the narrowest feature, or the sweep can step over it
    SCAN_MIN_STEP: float = 0.005     # adaptive: smallest step, PHYSICAL volts
    ADAPTIVE_TARGET_CHANGE: float = 0.2  # adaptive: aim for this much signal change (V) per step
    NUM_COARSE_POINTS: int = 51      # uniform scans only
    NUM_FINE_POINTS: int = 41
    MANUAL_SCAN_POINTS: int = 101    # uniform scans only
    SCAN_SETTLE_MS: float = 1.0      # wait after each move of control out before reading (ms)
    FAST_SWEEP: bool = True          # sweeps read only the searched signal, with the ADC at its
                                     # maximum rate: a few ms per point instead of ~0.2 s
    NUM_SAMPLES_PER_POINT: int = 5
    SMOOTHING_WINDOW: int = 3

    # --- General program parameters ---
    AUTOLOCK_MODE: str = "zero_crossing"   # "zero_crossing" or "dc_err_range"
    CROSSING_SIGN: str = "positive"        # "positive", "negative", or "both"
    MIN_CROSSING_SLOPE_FRACTION: float = 0.1  # ignore crossings shallower than this x the steepest one
    MIN_CROSSING_SYMMETRY: float = 0.5        # ignore lopsided crossings: smaller lobe / larger lobe
                                              # below this (e.g. between a PDH carrier and sideband)
    MIN_LOBE_HEIGHT_FRACTION: float = 0.3     # ignore crossings whose (smaller) lobe is below this x
                                              # the tallest symmetric crossing's (drops noise wiggles)

    # How autolock (zero-crossing mode) and "Lock to Selected" home in on the
    # chosen crossing: "fine_scan" = a second, finer sweep around it;
    # "follow" = servo control out onto the crossing in software, check it is
    # still the right crossing, and re-find it nearby if it has moved (following.py).
    LOCK_ACQUIRE: str = "fine_scan"
    SERVO_P_GAIN: float = 0.5        # fraction of the estimated distance to zero moved per step
    SERVO_I_GAIN: float = 0.1        # integral gain (same units), removes lag from steady drift
    SERVO_TOLERANCE: float = 0.05    # converged when |error| <= this x the crossing's lobe height
    SERVO_MAX_ITERATIONS: int = 200

    # After a successful lock, ramp control out linearly to a fixed bias (bias.py)
    LOCKED_BIAS_ENABLED: bool = False
    LOCKED_BIAS_SETPOINT: float = 0.0   # control out, PHYSICAL volts
    LOCKED_BIAS_STEP: float = 0.01      # V per step
    LOCKED_BIAS_RATE: float = 0.1       # V per second
    RESET_VOLTAGE_ON_FAILURE: float = 2.0  # control out, PHYSICAL volts
    PRIME_SETTLE_TIME: float = 0.1
    MONITOR_INTERVAL: float = 0.2          # fast: live display sampling rate (s)
    LOG_INTERVAL: float = 1.0              # slow: MQTT/Influx logging rate (s)
    MAX_SLEW_RATE: float = 100.0           # control out, PHYSICAL V/s; 0 = no limit
    LOCK_RETRY_DELAY: float = 1.0
    AUTOLOCK_RETRIES: int = 3              # retries after a failed autolock before it disengages
    LIVE_MONITOR_TIME_SPAN: float = 60.0   # seconds of history shown on the live monitor
    SHOW_DC_ERROR: bool = True             # plot DC error (scan and live monitor error plots)
    SAVE_SCAN_PLOTS: bool = True
    SCAN_PLOT_DIR: str = "scan_plots"
    PLAY_RELOCK_SOUND: bool = False                      # play static/laser-relocked.mp3 after a successful autolock
    RELOCK_SOUND_DEVICE: str = "plughw:CARD=Headphones"  # ALSA device (3.5 mm jack on a Pi 3/4); "" = system default

    # --- Scan tab "constant output" entry (control out, PHYSICAL volts) ---
    CONSTANT_OUTPUT_VOLTAGE: float = 2.0

    # --- Scan tab's last-used choices, so the page reopens with them. ---
    # "" = not chosen yet: the page shows AUTOLOCK_MODE / CROSSING_SIGN instead.
    MANUAL_SCAN_MODE: str = ""
    MANUAL_SCAN_SIGN: str = ""

    # --- Saved state, not a preference: autolock comes back engaged after a restart ---
    AUTOLOCK_ENGAGED: bool = False


settings = Settings()

FIELD_TYPES = {f.name: f.type for f in fields(Settings)}

CHOICES = {
    "AUTOLOCK_MODE": ("zero_crossing", "dc_err_range"),
    "CROSSING_SIGN": ("positive", "negative", "both"),
    "MANUAL_SCAN_MODE": ("", "zero_crossing", "dc_err_range"),
    "LOCK_ACQUIRE": ("fine_scan", "follow"),
    "MANUAL_SCAN_SIGN": ("", "positive", "negative", "both"),
}

# Human-readable autolock mode names for the page, plots and log.
MODE_DISPLAY_NAMES = {
    "zero_crossing": "Zero crossing",
    "dc_err_range": "DC error lock range",
}

# Lower bounds that keep the program working (e.g. a zero monitor interval
# would spin the monitor thread, a 1-point scan has no step size).
MINIMUMS = {
    "NUM_COARSE_POINTS": 2,
    "NUM_FINE_POINTS": 2,
    "MANUAL_SCAN_POINTS": 2,
    "SCAN_MAX_STEP": 1e-4,
    "SCAN_MIN_STEP": 1e-4,
    "ADAPTIVE_TARGET_CHANGE": 1e-4,
    "NUM_SAMPLES_PER_POINT": 1,
    "SMOOTHING_WINDOW": 1,
    "SCAN_SETTLE_MS": 0.0,
    "PRIME_SETTLE_TIME": 0.0,
    "MONITOR_INTERVAL": 0.01,
    "LOG_INTERVAL": 0.01,
    "MAX_SLEW_RATE": 0.0,
    "LOCK_RETRY_DELAY": 0.0,
    "AUTOLOCK_RETRIES": 0,
    "LIVE_MONITOR_TIME_SPAN": 1.0,
    "MIN_CROSSING_SLOPE_FRACTION": 0.0,
    "MIN_CROSSING_SYMMETRY": 0.0,
    "MIN_LOBE_HEIGHT_FRACTION": 0.0,
    "SERVO_P_GAIN": 0.01,
    "SERVO_I_GAIN": 0.0,
    "SERVO_TOLERANCE": 0.001,
    "SERVO_MAX_ITERATIONS": 10,
    "LOCKED_BIAS_STEP": 1e-4,
    "LOCKED_BIAS_RATE": 1e-4,
}

MAXIMUMS = {
    "MIN_CROSSING_SLOPE_FRACTION": 1.0,
    "MIN_CROSSING_SYMMETRY": 1.0,
    "MIN_LOBE_HEIGHT_FRACTION": 1.0,
    "SERVO_P_GAIN": 1.5,
    "SERVO_I_GAIN": 1.0,
    "SERVO_TOLERANCE": 1.0,
}


def coerce_value(field_name, raw):
    """
    Convert a raw value (a form entry string, or a value read from JSON) to
    the field's declared type, enforcing CHOICES, MINIMUMS and MAXIMUMS. Raises
    ValueError with a readable message if the value isn't acceptable.
    """
    field_type = FIELD_TYPES[field_name]
    if field_type is bool:
        if isinstance(raw, bool):
            value = raw
        else:
            value = str(raw).strip().lower() in ("1", "true", "yes", "on")
    elif field_type is int:
        value = int(raw)
    elif field_type is float:
        value = float(raw)
    else:
        value = str(raw)

    if field_name in CHOICES and value not in CHOICES[field_name]:
        raise ValueError(f"{field_name} must be one of {CHOICES[field_name]}, got {value!r}")
    if field_name in MINIMUMS and value < MINIMUMS[field_name]:
        raise ValueError(f"{field_name} must be >= {MINIMUMS[field_name]}, got {value}")
    if field_name in MAXIMUMS and value > MAXIMUMS[field_name]:
        raise ValueError(f"{field_name} must be <= {MAXIMUMS[field_name]}, got {value}")
    return value


def load_settings():
    """
    Overwrite `settings` in place with the values saved on this machine.
    Unknown or invalid entries are skipped (keeping their defaults), so an
    old or hand-edited file never stops the service from starting. Returns a
    message describing what happened, for the live log.
    """
    if not SETTINGS_PATH.exists():
        return f"No saved settings at {SETTINGS_PATH} - using defaults."
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("top level is not a JSON object")
    except (OSError, ValueError) as exc:
        return f"Could not read saved settings at {SETTINGS_PATH} ({exc}) - using defaults."

    skipped = []
    for name, raw in data.items():
        if name not in FIELD_TYPES:
            skipped.append(name)
            continue
        try:
            setattr(settings, name, coerce_value(name, raw))
        except (TypeError, ValueError):
            skipped.append(name)

    message = f"Loaded settings from {SETTINGS_PATH}."
    if skipped:
        message += f" Ignored unknown/invalid entries: {', '.join(skipped)}"
    return message


def save_settings():
    """
    Write the current settings to SETTINGS_PATH. Writes to a temporary file
    and renames it into place, so a crash mid-write can't leave a truncated
    settings file behind. Raises OSError on failure.
    """
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = SETTINGS_PATH.with_name(SETTINGS_PATH.name + ".tmp")
    tmp_path.write_text(json.dumps(asdict(settings), indent=2), encoding="utf-8")
    os.replace(tmp_path, SETTINGS_PATH)
