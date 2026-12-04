"""
Locked bias ramp: after a successful lock, move control out in small linear
steps to LOCKED_BIAS_SETPOINT while the PID holds the lock.

With a slow lock running, the PID takes up the change, so the bias the DAC
puts out during lock ends up at a fixed, known value (e.g. so the slow lock
zeroes the fast control voltage).

Runs in a background thread: LOCKED_BIAS_STEP volts per step, with steps
spaced LOCKED_BIAS_STEP / LOCKED_BIAS_RATE seconds apart. Anything else that
drives control out (a scan, autolock, Lock to Selected, Set Output) calls
cancel_bias_ramp() first, and Stop cancels it too; it then stays where it got to.
"""

import threading

import numpy as np

from . import state
from .channels import control_out_to_dac_volts, dac_volts_to_control_out
from .config import VDD_VOLTAGE, settings
from .hardware import set_control_out

_cancel = threading.Event()
_thread = None
_guard = threading.Lock()


def cancel_bias_ramp(log_fn=None):
    """Stop a running ramp (control out stays where it got to). Returns True if one was running."""
    global _thread
    with _guard:
        thread = _thread
        _thread = None
    if thread is None or not thread.is_alive():
        return False
    _cancel.set()
    thread.join(timeout=5.0)
    if log_fn:
        log_fn("Bias ramp stopped.")
    return True


def _reachable(v_physical):
    """Nearest control out the DAC can actually produce (0..VDD raw)."""
    v_dac = min(max(control_out_to_dac_volts(v_physical), 0.0), VDD_VOLTAGE)
    return dac_volts_to_control_out(v_dac)


def _ramp(start, target, step, interval, log_fn):
    v = start
    try:
        while abs(target - v) > 1e-9:
            if _cancel.wait(interval) or state.stop_event.is_set():
                log_fn(f"Bias ramp stopped at control out = {v:.4f} V physical.")
                return
            v += float(np.clip(target - v, -step, step))
            set_control_out(v)
        log_fn(f"Control out at the locked bias setpoint: {target:.4f} V physical.")
    except Exception as exc:
        log_fn(f"Bias ramp failed at {v:.4f} V: {exc!r}")
    finally:
        state.bias_ramping.clear()


def start_bias_ramp(lock_v, log_fn=state.log):
    """
    After a successful lock at control out `lock_v` (physical V): if the
    locked-bias ramp is enabled, start ramping to LOCKED_BIAS_SETPOINT in the
    background. Replaces any ramp already running.
    """
    global _thread
    cancel_bias_ramp()
    if not settings.LOCKED_BIAS_ENABLED:
        return
    target = settings.LOCKED_BIAS_SETPOINT
    reachable = _reachable(target)
    if abs(reachable - target) > 1e-6:
        log_fn(f"Locked bias setpoint {target:.4f} V is outside what the DAC can reach; "
               f"ramping to {reachable:.4f} V instead.")
        target = reachable
    if abs(target - lock_v) <= 1e-9:
        return
    step = abs(settings.LOCKED_BIAS_STEP)
    interval = step / settings.LOCKED_BIAS_RATE
    duration = abs(target - lock_v) / settings.LOCKED_BIAS_RATE
    log_fn(f"Ramping control out from {lock_v:.4f} V to the locked bias setpoint {target:.4f} V "
           f"({step:g} V every {interval:.3g} s, about {duration:.1f} s).")
    _cancel.clear()
    state.bias_ramping.set()
    thread = threading.Thread(target=_ramp, args=(lock_v, target, step, interval, log_fn), daemon=True)
    with _guard:
        _thread = thread
    thread.start()
