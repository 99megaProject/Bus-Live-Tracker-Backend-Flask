import os
from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo(os.getenv("APP_TZ", "Asia/Kolkata"))
SKIP_GEOFENCE = os.getenv("DEBUG_SKIP_GEOFENCE") == "1"

_sim = {"real0": None, "sim0": None, "speed": 1.0}


def _real_now() -> datetime:
    return datetime.now(TZ).replace(tzinfo=None)   # naive IST


def parse_sim(s: str) -> datetime:
    """'08:05', '08:05:30' or '2026-10-06 08:05' -> datetime (time-only means today)."""
    s = s.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%H:%M:%S", "%H:%M"):
        try:
            d = datetime.strptime(s, fmt)
        except ValueError:
            continue
        return d if "%Y" in fmt else datetime.combine(_real_now().date(), d.time())
    raise ValueError(f"Bad time: {s}")


def set_sim(sim_dt: datetime, speed: float = 1.0):
    _sim.update(real0=_real_now(), sim0=sim_dt, speed=speed)


def clear_sim():
    _sim.update(real0=None, sim0=None, speed=1.0)


def is_simulated() -> bool:
    return _sim["real0"] is not None


def now() -> datetime:
    if not is_simulated():
        return _real_now()
    return _sim["sim0"] + (_real_now() - _sim["real0"]) * _sim["speed"]


# optional: start the server with SIM_NOW=08:05 SIM_SPEED=5
if os.getenv("SIM_NOW"):
    set_sim(parse_sim(os.environ["SIM_NOW"]), float(os.getenv("SIM_SPEED", "1")))