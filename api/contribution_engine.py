import json
import math
from datetime import timedelta
from flask import Blueprint, request

from services.cache import Cache
from utils import clock
from utils.responses import success, error
from utils.eta_helper import parse_supabase_time, load_state, build_payload, BusStateError, STATE_TTL
from utils.decorators import member_required

contrib_bp = Blueprint('contrib_bp', __name__)

STATUS_ARRIVED = "arrived"
STATUS_NOT_ARRIVED = "not-arrived"
STATUS_DEPARTED = "departed"
STATUS_PASSED_BY = "passed-by"
STATUS_ARRIVING = "arriving"
VALID_STATUSES = {STATUS_ARRIVED, STATUS_NOT_ARRIVED, STATUS_DEPARTED, STATUS_PASSED_BY, STATUS_ARRIVING}

# collapse the 5 user statuses into 3 facts the engine understands
NORMALIZE = {
    STATUS_NOT_ARRIVED: STATUS_NOT_ARRIVED,
    STATUS_ARRIVING: STATUS_NOT_ARRIVED,    # "almost here" still means "not here yet"
    STATUS_ARRIVED: STATUS_ARRIVED,
    STATUS_DEPARTED: STATUS_DEPARTED,
    STATUS_PASSED_BY: STATUS_DEPARTED,
}
EVENT_RANK = {STATUS_NOT_ARRIVED: 0, STATUS_ARRIVED: 1, STATUS_DEPARTED: 2}
NOT_ARRIVED_BUFFER_MIN = 2


def _calculate_distance(lat1, lon1, lat2, lon2) -> float:
    R = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _is_within_radius(user_lat, user_lon, stop_geom, radius_m=80) -> tuple[bool, float]:
    if user_lat is None or user_lon is None or not stop_geom:
        return False, float('inf')
    coords = stop_geom.get("coordinates", [])
    if len(coords) < 2:
        return False, float('inf')
    dist = _calculate_distance(user_lat, user_lon, coords[1], coords[0])
    return dist <= radius_m, dist


def _apply_event(state: dict, target: dict, event: str, now) -> int:
    """Set the anchor and ripple an absolute delay to the target stop and everything after it."""
    default_dt = parse_supabase_time(target["default_time"], now.date())
    delay = max(0, int((now - default_dt).total_seconds() // 60))
    if event == STATUS_NOT_ARRIVED:
        delay += NOT_ARRIVED_BUFFER_MIN       # it's at least a couple of minutes away

    for s in state["route_info"]["stops"]:
        if s["stop_order"] >= target["stop_order"]:
            s["delayed_by"] = delay
            if event != STATUS_NOT_ARRIVED and s["stop_id"] == target["stop_id"]:
                s["today_reached_time"] = now.strftime("%H:%M:%S")

    state["anchor"] = {
        "stop_order": target["stop_order"],
        "stop_id": target["stop_id"],
        "event": event,
        "reported_at": now.isoformat(),
        "delay": delay,
    }
    return delay


@contrib_bp.route('/api/contribution', methods=['POST'])
@member_required
def process_contribution():
    now = clock.now()
    p = request.get_json(silent=True) or {}
    bus_number, stop_id = p.get("bus_number"), p.get("stop_id")
    raw_status = p.get("status")

    if raw_status not in VALID_STATUSES:
        return error(message=f"Invalid status. Must be one of {VALID_STATUSES}", status=400)
    event = NORMALIZE[raw_status]

    try:
        key, state = load_state(bus_number, now)     # builds from DB if cache is cold
    except BusStateError as e:
        return error(message=e.message, status=e.status)

    stops = state["route_info"]["stops"]
    target = next((s for s in stops if s["stop_id"] == stop_id), None)
    if not target:
        return error(message="Stop not found on this bus's current route.", status=404)

    if not clock.SKIP_GEOFENCE:
        ok, _ = _is_within_radius(p.get("lat"), p.get("lon"), target.get("geom"), radius_m=80)
        if not ok:
            return error(message="Verification failed: Location is not within 80m of the stop.", status=403)

    # ordering guard: ignore anything older than what we already know
    anchor = state.get("anchor")
    new_key = (target["stop_order"], EVENT_RANK[event])
    if anchor:
        old_key = (anchor["stop_order"], EVENT_RANK[anchor["event"]])
        if new_key < old_key:
            return error(message="Your contribution is outdated: the bus has already moved on.", status=409)
        if new_key == old_key and event != STATUS_NOT_ARRIVED:
            return success(message="Already up to date.", data=build_payload(state, now))

    # "not here yet" only carries information once the (delayed) ETA has actually passed
    if event == STATUS_NOT_ARRIVED:
        default_dt = parse_supabase_time(target["default_time"], now.date())
        expected = default_dt + timedelta(minutes=target.get("delayed_by", 0))
        if now <= expected:
            return success(message="Bus isn't due yet. No update needed.", data=build_payload(state, now))

    _apply_event(state, target, event, now)
    Cache.set(key, json.dumps(state), ex=STATE_TTL)
    return success(message="Contribution processed and ETA updated.", data=build_payload(state, now))


@contrib_bp.route('/api/contribution-next', methods=['POST'])
@member_required
def contribution_next():
    """Polling: if the user walked away from the stop while the bus was unconfirmed, assume they boarded."""
    now = clock.now()
    p = request.get_json(silent=True) or {}
    bus_number, stop_id = p.get("bus_number"), p.get("stop_id")
    lat, lon = p.get("lat"), p.get("lon")

    if not bus_number or stop_id is None or lat is None or lon is None:
        return success(data={"terminate": True})
    try:
        key, state = load_state(bus_number, now)
    except BusStateError:
        return success(data={"terminate": True})

    target = next((s for s in state["route_info"]["stops"] if s["stop_id"] == stop_id), None)
    if not target:
        return success(data={"terminate": True})

    still_there, dist = _is_within_radius(lat, lon, target.get("geom"), radius_m=150)
    if still_there:
        return success(message="User still waiting at stop.",
                       data={"terminate": False, "distance_m": round(dist, 1)})

    anchor = state.get("anchor")
    already_known = anchor and (anchor["stop_order"], EVENT_RANK[anchor["event"]]) >= (target["stop_order"], EVENT_RANK[STATUS_DEPARTED])
    due = now >= parse_supabase_time(target["default_time"], now.date()) + timedelta(minutes=target.get("delayed_by", 0)) - timedelta(minutes=2)

    if not already_known and due:      # guard: walking away before the bus is due isn't boarding
        _apply_event(state, target, STATUS_DEPARTED, now)
        Cache.set(key, json.dumps(state), ex=STATE_TTL)

    return success(message="User detected away from stop. Assumed boarded. Polling terminated.",
                   data={"terminate": True, "distance_m": round(dist, 1)})