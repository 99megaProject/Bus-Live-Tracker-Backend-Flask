import json
import math
from datetime import datetime, timedelta
from flask import Blueprint, request

from services.cache import Cache
from services.database import Database
from utils.responses import success, error
from utils.eta_helper import parse_supabase_time

contrib_bp = Blueprint('contrib_bp', __name__)

# Standardized Status Enums
STATUS_ARRIVED = "arrived"
STATUS_NOT_ARRIVED = "not-arrived"
STATUS_DEPARTED = "departed"
STATUS_PASSED_BY = "passed-by"
STATUS_ARRIVING = "arriving"

VALID_STATUSES = {STATUS_ARRIVED, STATUS_NOT_ARRIVED, STATUS_DEPARTED, STATUS_PASSED_BY, STATUS_ARRIVING}


def _calculate_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Reusable Haversine formula to calculate distance between two coordinates in meters."""
    R = 6371000  # Earth radius in meters
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    
    a = (math.sin(delta_phi / 2) ** 2 + 
         math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2)
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    
    return R * c


def _is_within_radius(user_lat: float, user_lon: float, stop_geom: dict, radius_m: int = 80) -> tuple[bool, float]:
    """
    Verifies location using cached geometries instead of hitting the database.
    Returns (is_within_radius, distance_in_meters).
    """
    if not user_lat or not user_lon or not stop_geom:
        return False, float('inf')
        
    coords = stop_geom.get("coordinates", [])
    stop_lon, stop_lat = coords if len(coords) >= 2 else (None, None)
    
    if stop_lat is None or stop_lon is None:
        return False, float('inf')
        
    distance = _calculate_distance(user_lat, user_lon, stop_lat, stop_lon)
    return distance <= radius_m, distance


def _calculate_and_update_forward_stops(cached_data: dict, current_stop_id: int, reported_status: str, reported_time: datetime, delay_minutes: int):
    """Updates the bus's curr_info and ripples the delay forward to all subsequent stops."""
    route_info = cached_data.get("route_info", {})
    stops = route_info.get("stops", [])

    print("entering here _calc")
    
    passed_current_stop = False
    current_stop_name = None
    current_geom = None
    current_stop_order = -1
    curr_stop_in_btw = None
    curr_stop_default_time = None

    next_stop_name = None
    next_stop_default_time = None
    next_stop_delayed = 0
    
    

    for idx, stop in enumerate(stops):
        if stop["stop_id"] == current_stop_id:
            passed_current_stop = True
            current_stop_name = stop.get("stop_name")
            current_geom = stop.get("geom")
            current_stop_order = stop.get("stop_order", -1)
            curr_stop_in_btw = stop.get("in_btw_dist")
            curr_stop_default_time = stop.get("default_time")
            stop["today_reached_time"] = reported_time.strftime("%H:%M:%S") if reported_status in [STATUS_ARRIVED, STATUS_DEPARTED] else None

            if idx < len(stops) - 1: 
                next_stop_name = stops[idx+1].get('stop_name')
                next_stop_default_time = stops[idx+1].get('default_time')
                next_stop_delayed = stops[idx+1].get('delayed_by', 0)
            
        if passed_current_stop:
            stop["delayed_by"] = delay_minutes
            # break
    if reported_status in [STATUS_NOT_ARRIVED] : reported_status= f"Approching {current_stop_name}"
    
    cached_data["curr_info"] = {
        "geom": current_geom,
        "last_updated_time": reported_time.isoformat(),
        "stop_name": current_stop_name,
        "stop_order": current_stop_order,
        "verified": True,
        "verified_by": "user",
        "verified_person_id": None,
        "status": reported_status,
        "delayed_by": delay_minutes,
        "next_stop_delayed" : delay_minutes,
        "next_stop_name": next_stop_name,
        "next_stop_default_time": next_stop_default_time, 
        "next_stop_delayed": delay_minutes,
        "default_time" : curr_stop_default_time,
        "in_btw_dist" : curr_stop_in_btw,
        "contributed" : True,
        "time_taken" : cached_data["curr_info"].get("time_taken")
    }

    # if not cached_data["curr_info"].get("time_taken") :
    #     cached_data["curr_info"]['time_taken'] = delay_minutes

    return cached_data


@contrib_bp.route('/api/contribution', methods=['POST'])
def process_contribution():
    payload = request.get_json(silent=True) or {}
    
    bus_number = payload.get("bus_number")
    stop_id = payload.get("stop_id")
    reported_status = payload.get("status")
    user_lat = payload.get("lat")
    user_lon = payload.get("lon")
    curr_req_time_str = payload.get("curr_req_time") 

    if reported_status not in VALID_STATUSES:
        return error(message=f"Invalid status. Must be one of {VALID_STATUSES}", status=400)

    cache_key = f"bus:{bus_number}"
    cached_raw = Cache.get(cache_key)
    
    if not cached_raw:
        return error(message="Bus is not currently active or tracked in the system.", status=404)

    cached_data = json.loads(cached_raw)
    stops = cached_data.get("route_info", {}).get("stops", [])
    
    target_stop = next((s for s in stops if s["stop_id"] == stop_id), None)
    if not target_stop:
        return error(message="Stop not found on this bus's current route.", status=404)

    # Verify location using cached geometry (Ultra-fast, no DB call)
    is_valid_loc, _ = _is_within_radius(user_lat, user_lon, target_stop.get("geom"), radius_m=80)
    if not is_valid_loc:
        return error(message="Verification failed: Location is not within 80m of the stop.", status=403)

    # Compare times using shared helper for consistent date matching
    curr_req_dt = parse_supabase_time(curr_req_time_str)
    default_dt = parse_supabase_time(target_stop["default_time"])
    
    # Bug Fix: Respect the stop's existing delay to calculate true expected time
    expected_dt = default_dt + timedelta(minutes=target_stop.get("delayed_by", 0))

    if curr_req_dt > expected_dt:
        current_bus_status = cached_data.get("curr_info", {}).get("status")
        target_stop_order = target_stop.get('stop_order')
        curr_stop_order = cached_data.get("curr_info", {}).get("stop_order")
        curr_stop_order_verified = cached_data.get("curr_info", {}).get("verified")

        # Bug Fix: Logically, a report is invalid if the bus has ALREADY passed the target stop
        if curr_stop_order > target_stop_order and curr_stop_order_verified:
            return error(message="Your stop contribution is not valid now.", status=404)

        if current_bus_status == reported_status and curr_stop_order_verified:
            return success(message="Contribution acknowledged. Bus status is already up to date.", data=cached_data)
    
        # Calculate absolute delay against original default time
        delay_minutes = int((curr_req_dt - default_dt).total_seconds() / 60)

        if reported_status == 'not-arrived': delay_minutes+=2 # add 2min more

        cached_data = _calculate_and_update_forward_stops(
            cached_data=cached_data,
            current_stop_id=stop_id,
            reported_status=reported_status,
            reported_time=datetime.now(),
            delay_minutes=delay_minutes if delay_minutes > 0 else 0
        )
        
        Cache.set(cache_key, json.dumps(cached_data), ex=3600)
        return success(message="Contribution processed and ETA updated.", data=cached_data)

    else:
        if reported_status == STATUS_ARRIVED:
            cached_data = _calculate_and_update_forward_stops(
                cached_data=cached_data,
                current_stop_id=stop_id,
                reported_status=reported_status,
                reported_time=datetime.now(),
                delay_minutes=0
            )
            Cache.set(cache_key, json.dumps(cached_data), ex=3600)
            return success(message="Bus arrived early. Status updated.", data=cached_data)
            
        return success(message="Time is prior to expected time. No delay updates required.")


@contrib_bp.route('/api/contribution-next', methods=['POST'])
def contribution_next():
    """
    Lightweight polling endpoint to determine if a user has boarded the bus.
    Requires no database calls. Returns a flag telling the frontend whether to terminate polling.
    """
    payload = request.get_json(silent=True) or {}
    bus_number = payload.get("bus_number")
    stop_id = payload.get("stop_id")
    user_lat = payload.get("lat")
    user_lon = payload.get("lon")

    # If payload is broken, terminate the frontend loop immediately
    if not all([bus_number, stop_id, user_lat, user_lon]):
        return success(data={"terminate": True})

    cache_key = f"bus:{bus_number}"
    cached_raw = Cache.get(cache_key)
    
    if not cached_raw:
        return success(data={"terminate": True})

    cached_data = json.loads(cached_raw)
    stops = cached_data.get("route_info", {}).get("stops", [])
    
    target_stop = next((s for s in stops if s["stop_id"] == stop_id), None)
    if not target_stop:
        return success(data={"terminate": True})

    # Check if user has moved significantly away from the stop (e.g., >150 meters)
    is_still_at_stop, dist = _is_within_radius(user_lat, user_lon, target_stop.get("geom"), radius_m=150)

    if not is_still_at_stop:
        curr_status = cached_data.get("curr_info", {}).get("status")
        
        # If they moved away and the bus is still marked as not-arrived, assume they boarded
        if curr_status in [STATUS_NOT_ARRIVED, "not-reached"]:
            cached_data = _calculate_and_update_forward_stops(
                cached_data=cached_data,
                current_stop_id=stop_id,
                reported_status=STATUS_DEPARTED,
                reported_time=datetime.now(),
                delay_minutes=target_stop.get("delayed_by", 0) # Maintain the current known delay
            )
            Cache.set(cache_key, json.dumps(cached_data), ex=3600)
            
        return success(
            message="User detected away from stop. Assumed boarded. Polling terminated.", 
            data={"terminate": True, "distance_m": round(dist, 1)}
        )

    # User is still inside the 150m geofence. Keep polling.
    return success(
        message="User still waiting at stop.", 
        data={"terminate": False, "distance_m": round(dist, 1)}
    )