import json
from datetime import datetime, timedelta

from services.cache import Cache
from services.database import Database
from utils import clock

STATE_TTL = 6 * 3600
OVERDUE_RELEASE_MIN = 10   # stop trusting a "not-arrived" report this long after its ETA
DWELL_MIN = 2


class BusStateError(Exception):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.message, self.status = message, status


# ---------- time helpers ----------
def parse_supabase_time(time_str, today=None) -> datetime | None:
    """'HH:MM[:SS]' -> datetime on `today` (defaults to the app clock's date)."""
    if not time_str:
        return None
    s = str(time_str).split(".")[0].split("+")[0]
    fmt = "%H:%M:%S" if s.count(":") == 2 else "%H:%M"
    t = datetime.strptime(s, fmt).time()
    return datetime.combine(today or clock.now().date(), t)


def time_diff_minutes(time1_str: str, time2_str: str) -> float:
    t1, t2 = parse_supabase_time(time1_str), parse_supabase_time(time2_str)
    if not t1 or not t2:
        return 0.0
    return (t2 - t1).total_seconds() / 60.0


def fmt_dist(m: float) -> str:
    if m >= 1000:
        return f"{m / 1000:.1f}".rstrip("0").rstrip(".") + "km"
    return f"{int(round(m / 100.0) * 100)}m"


def bus_cache_key(bus_number: str, now: datetime | None = None) -> str:
    now = now or clock.now()
    return f"bus:{bus_number}:{now:%Y%m%d}"      # date in key => no stale delays across days


def _expected(stop: dict, today) -> datetime | None:
    dt = parse_supabase_time(stop.get("default_time"), today)
    return dt + timedelta(minutes=stop.get("delayed_by", 0)) if dt else None


# ---------- state loading (cache, else build from DB once per day) ----------
def load_state(bus_number: str, now: datetime | None = None):
    now = now or clock.now()
    key = bus_cache_key(bus_number, now)

    raw = Cache.get(key)
    if raw:
        return key, json.loads(raw)

    bus = Database.select("buses", filters={"bus_number": bus_number}, single=True)
    if not bus:
        raise BusStateError("Bus not found", 404)
    route_id = bus.get("current_route_id")
    if not route_id:
        raise BusStateError("Bus is not currently assigned to an active route", 400)

    route = Database.select("routes", filters={"id": route_id}, columns="id, name", single=True)
    route_stops = Database.select("route_stops", filters={"route_id": route_id}, order_by="stop_order")
    if not route_stops:
        raise BusStateError("No stops found for this route", 404)

    stops_data = Database.select_in("stops", column="id",
                                    values=[s["stop_id"] for s in route_stops],
                                    columns="id, name, geom")
    stops_map = {s["id"]: s for s in stops_data}

    stops = []
    for idx, rs in enumerate(route_stops):
        detail = stops_map.get(rs["stop_id"], {})
        item = {
            "stop_id": rs["stop_id"],
            "stop_name": detail.get("name"),
            "geom": detail.get("geom"),
            "dist_from_start_m": rs["dist_from_start_m"],
            "stop_order": rs["stop_order"],
            "default_time": str(rs["default_time"]) if rs["default_time"] else None,
            "today_reached_time": None,
            "delayed_by": 0,
            "in_btw_dist": None,
            "in_btw_time": None,
        }
        if idx < len(route_stops) - 1:
            nxt = route_stops[idx + 1]
            d0, d1 = rs.get("dist_from_start_m"), nxt.get("dist_from_start_m")
            item["in_btw_dist"] = (d1 - d0) if d0 is not None and d1 is not None else 0
            item["in_btw_time"] = time_diff_minutes(item["default_time"], str(nxt.get("default_time")))
        stops.append(item)

    state = {
        "route_info": {"route_id": route_id, "route_name": route.get("name") if route else None, "stops": stops},
        "anchor": None,   # last user-verified event: {stop_order, event, reported_at}
    }
    Cache.set(key, json.dumps(state), ex=STATE_TTL)
    return key, state


# ---------- the core: pure function, state + clock -> curr_info ----------
def compute_curr_info(stops: list, anchor: dict | None, now: datetime) -> dict | None:
    if not stops:
        return None
    today = now.date()
    exp = [_expected(s, today) for s in stops]
    if any(e is None for e in exp):
        return None
    n = len(stops)

    anchor_idx = None
    if anchor:
        anchor_idx = next((i for i, s in enumerate(stops) if s["stop_order"] == anchor["stop_order"]), None)

    # 1) where does the schedule (with delays) say the bus is?
    last_idx = -1
    for i, e in enumerate(exp):
        if e <= now:
            last_idx = i
        else:
            break

    # 2) let the user-verified anchor override the schedule
    pending_idx = None      # stop the bus is reported NOT to have reached yet
    verified = False
    if anchor and anchor_idx is not None:
        if anchor["event"] == "not-arrived":
            if now <= exp[anchor_idx] + timedelta(minutes=OVERDUE_RELEASE_MIN):
                pending_idx = anchor_idx
                last_idx = min(last_idx, anchor_idx - 1)   # bus is BEFORE that stop
                verified = True
        else:  # arrived / departed
            last_idx = max(last_idx, anchor_idx)
            verified = (last_idx == anchor_idx)

    cur = stops[last_idx] if last_idx >= 0 else None
    nxt = stops[last_idx + 1] if last_idx + 1 < n else None
    nxt_exp = exp[last_idx + 1] if nxt else None

    info = {
        "geom": cur.get("geom") if cur else None,
        "last_updated_time": now.isoformat(),
        "stop_name": cur["stop_name"] if cur else None,
        "stop_order": cur["stop_order"] if cur else -1,
        "verified": verified,
        "verified_by": "user" if verified else "system",
        "contributed": verified,
        "next_stop_name": nxt["stop_name"] if nxt else None,
        "next_stop_default_time": nxt["default_time"] if nxt else None,
        "next_stop_delayed": nxt.get("delayed_by", 0) if nxt else 0,
        "next_stop_eta": nxt_exp.strftime("%H:%M") if nxt_exp else None,
        "delayed_by": (cur or nxt or {}).get("delayed_by", 0),
        "default_time": cur["default_time"] if cur else None,
        "in_btw_dist": cur.get("in_btw_dist") if cur else None,
        "time_taken": cur.get("in_btw_time") if cur else None,
    }

    # 3) status text
    if cur is None:                                            # nothing has happened yet
        if pending_idx == 0:
            info.update(phase="delayed",
                        status=f"Delayed · expected at {nxt['stop_name']} by {exp[0]:%H:%M}")
        else:
            info.update(phase="not_started", status=f"Starts at {exp[0]:%H:%M}")

    elif nxt is None:                                          # at / past the last stop
        done = now >= exp[last_idx] + timedelta(minutes=DWELL_MIN)
        info.update(phase="finished" if done else "at_stop",
                    status="Trip completed" if done else f"Arrived at {cur['stop_name']}")

    elif pending_idx is not None and pending_idx == last_idx + 1:   # user said: not here yet
        d = nxt.get("delayed_by", 0)
        if now <= nxt_exp:
            status = f"Delayed {d} min · expected at {nxt['stop_name']} by {nxt_exp:%H:%M}"
        else:
            status = f"Running late · {nxt['stop_name']} not reached yet (was expected {nxt_exp:%H:%M})"
        info.update(phase="delayed", status=status)

    elif (anchor and anchor["event"] == "arrived" and anchor_idx == last_idx
          and now - datetime.fromisoformat(anchor["reported_at"]) < timedelta(minutes=DWELL_MIN)):
        info.update(phase="at_stop", status=f"Arrived at {cur['stop_name']}")

    else:                                                      # in transit between cur -> nxt
        dist = cur.get("in_btw_dist") or 0
        leg_min = max((nxt_exp - exp[last_idx]).total_seconds() / 60.0, 1.0)   # delayed leg length
        elapsed = max((now - exp[last_idx]).total_seconds() / 60.0, 0.0)
        remaining = dist * (1 - min(elapsed / leg_min, 1.0))
        if elapsed < 1:
            status = f"Departed {cur['stop_name']}"
        elif remaining < 50:
            status = f"Arriving at {nxt['stop_name']}"
        else:
            status = f"{fmt_dist(remaining)} to {nxt['stop_name']}"
        info.update(phase="in_transit", status=status)

    return info


def build_payload(state: dict, now: datetime | None = None) -> dict:
    now = now or clock.now()
    return {
        "route_info": state["route_info"],
        "curr_info": compute_curr_info(state["route_info"]["stops"], state.get("anchor"), now),
    }


def get_curr_info(bus_number: str, state: dict | None = None, now: datetime | None = None):
    now = now or clock.now()
    if state is None:
        _, state = load_state(bus_number, now)
    return compute_curr_info(state["route_info"]["stops"], state.get("anchor"), now)