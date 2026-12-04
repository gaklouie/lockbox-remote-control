"""
Background threads: the always-on monitor loop, and the manual scan.

Results go to the web service through state.event_queue.
"""

import time

from . import state
from .channels import DISPLAY_NAMES
from .config import MODE_DISPLAY_NAMES, save_settings, settings
from .hardware import read_physical, short_caps_and_block_pid
from .bias import cancel_bias_ramp
from .locking import autolock_once
from .scanning import ScanStopped, sweep
from .signal_processing import (find_crossing_candidates, find_safe_range_segments,
                                is_within, smooth_signal)
from .telemetry import publish_values


def monitor_loop():
    """
    Read all channels every MONITOR_INTERVAL for the live display, publish
    to MQTT every LOG_INTERVAL, and - if autolock is engaged - run an
    autolock whenever the trigger condition for the current mode fires
    (see _autolock_with_retries). Pauses while a manual scan or an
    on-demand autolock owns control out.
    """
    last_log_time = 0.0
    while not state.stop_event.is_set():
        if (state.manual_scan_active.is_set() or state.autolock_running.is_set()
                or state.lock_acquiring.is_set()):
            time.sleep(0.2)
            continue

        try:
            values = read_physical(num_samples=1)
        except Exception as exc:
            state.log(f"Monitor read failed: {exc!r}")
            time.sleep(1.0)
            continue
        state.event_queue.put(("reading", time.time(), values))  # always feeds the fast live display

        now = time.time()
        if now - last_log_time >= settings.LOG_INTERVAL:
            publish_values(values)
            last_log_time = now

        if state.autolock_engaged.is_set():
            if settings.AUTOLOCK_MODE == "dc_err_range":
                triggered = not is_within(values["dc_err"], settings.DC_ERR_SAFE_MIN, settings.DC_ERR_SAFE_MAX)
                trigger_msg = (f"dc_err={values['dc_err']:.4f}V outside lock range "
                               f"[{settings.DC_ERR_SAFE_MIN}, {settings.DC_ERR_SAFE_MAX}]")
            else:
                slow_ok = is_within(values["slow_output"], settings.SLOW_OUTPUT_SAFE_MIN, settings.SLOW_OUTPUT_SAFE_MAX)
                fast_ok = is_within(values["fast_output"], settings.FAST_OUTPUT_SAFE_MIN, settings.FAST_OUTPUT_SAFE_MAX)
                triggered = not (slow_ok and fast_ok)
                trigger_msg = f"slow_ok={slow_ok} fast_ok={fast_ok}"

            if triggered:
                state.log(f"Trigger: {trigger_msg}")
                _autolock_with_retries()
                continue

        time.sleep(settings.MONITOR_INTERVAL)


def _wait_while_engaged(seconds):
    """Sleep up to `seconds`; return False early if autolock is disengaged or the program stops."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if state.stop_event.is_set() or not state.autolock_engaged.is_set():
            return False
        time.sleep(0.1)
    return not state.stop_event.is_set() and state.autolock_engaged.is_set()


def _autolock_with_retries():
    """
    Run autolock; if it fails, wait LOCK_RETRY_DELAY and try again, up to
    AUTOLOCK_RETRIES more times - without waiting for the trigger to fire
    again. (A failed attempt leaves B/C/D high, which holds the PID off and
    typically brings the outputs back inside their safe ranges, so the
    trigger alone would never ask for another attempt.)

    If every attempt fails, autolock is disengaged, so it doesn't sit there
    silently with the PID off. B/C/D stay high and control out stays at the
    reset voltage: releasing an unlocked PID could rail the outputs.
    Disengaging or Stop interrupts the retries.
    """
    attempts = 1 + settings.AUTOLOCK_RETRIES
    for attempt in range(1, attempts + 1):
        if attempt > 1:
            state.log(f"Autolock retry {attempt - 1} of {attempts - 1} in {settings.LOCK_RETRY_DELAY:g} s...")
            if not _wait_while_engaged(settings.LOCK_RETRY_DELAY):
                return
        if not state.autolock_engaged.is_set() or state.stop_event.is_set():
            return
        if autolock_once():
            return
    if state.autolock_engaged.is_set():
        state.autolock_engaged.clear()
        settings.AUTOLOCK_ENGAGED = False
        try:
            save_settings()
        except OSError as exc:
            state.log(f"WARNING: could not save settings: {exc}")
        state.log(f"Autolock failed {attempts} time(s) in a row - autolock disengaged. "
                  f"B/C/D left high (PID off); control out at {settings.RESET_VOLTAGE_ON_FAILURE:g} V.")


def run_manual_scan(v_min, v_max, num_points, mode, crossing_sign, adaptive):
    """
    Sweep control out from v_min to v_max (physical volts), then find lock
    candidates for `mode` and hand everything to the Scan tab via "scan_done".
    num_points is only used for a uniform (non-adaptive) sweep; an adaptive
    sweep follows the signal that `mode` searches.
    """
    state.manual_scan_active.set()
    state.stop_scan_requested.clear()
    cancel_bias_ramp(state.log)            # the scan takes over control out
    try:
        state.log(f"Starting manual scan ({MODE_DISPLAY_NAMES[mode]}, sign={crossing_sign}, "
                  f"{'adaptive' if adaptive else f'{num_points} uniform'} points)...")
        short_caps_and_block_pid()

        track_signal = "error" if mode == "zero_crossing" else "dc_err"
        started = time.time()
        voltages, trace = sweep(
            v_min, v_max, num_points, track_signal, adaptive=adaptive,
            on_point=lambda _values, fraction: state.event_queue.put(("scan_progress", fraction)),
        )
        duration = time.time() - started

        if mode == "zero_crossing":
            signal_smoothed = smooth_signal(voltages, trace["error"], settings.SMOOTHING_WINDOW)
            crossings = find_crossing_candidates(voltages, signal_smoothed, crossing_sign,
                                                 settings.MIN_CROSSING_SLOPE_FRACTION,
                                                 settings.MIN_CROSSING_SYMMETRY,
                                                 settings.MIN_LOBE_HEIGHT_FRACTION)
            candidates = [
                {"lock_voltage": c.voltage,
                 "label": (f"V={c.voltage:.4f} V   slope={c.slope:.4f}   symmetry={c.symmetry:.2f}   "
                           f"lobe={1000 * c.lobe:.1f} mV"),
                 "start": None, "end": None,
                 "crossing": c._asdict()}       # everything "Lock to Selected" needs to follow it
                for c in crossings
            ]
        else:
            signal_smoothed = smooth_signal(voltages, trace["dc_err"], settings.SMOOTHING_WINDOW)
            segments = find_safe_range_segments(voltages, signal_smoothed,
                                                settings.DC_ERR_SAFE_MIN, settings.DC_ERR_SAFE_MAX)
            candidates = [
                {"lock_voltage": mid, "label": f"V={mid:.4f} V   range=[{s:.4f}, {e:.4f}]  width={w:.4f}",
                 "start": s, "end": e}
                for s, e, mid, w in segments
            ]

        state.event_queue.put(("scan_done", {
            "voltages": voltages, "trace": trace, "mode": mode,
            "signal_smoothed": signal_smoothed, "candidates": candidates,
        }))
        state.log(f"Manual scan complete - {len(voltages)} points in {duration:.2f} s "
                  f"({1000 * duration / len(voltages):.1f} ms/point"
                  f"{', fast: ' + DISPLAY_NAMES[track_signal] + ' only' if settings.FAST_SWEEP else ''}), "
                  f"{len(candidates)} candidate(s) found.")
    except ScanStopped as exc:
        # Control out stays where the sweep stopped; B/C/D stay HIGH (PID blocked).
        state.log(f"Manual scan {exc}. B/C/D left high (PID off).")
        state.event_queue.put(("scan_done", None))
    except Exception as exc:
        state.log(f"Manual scan failed: {exc!r}")
        state.event_queue.put(("scan_done", None))
    finally:
        state.stop_scan_requested.clear()
        state.manual_scan_active.clear()
