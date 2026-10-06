import json
from datetime import datetime
from flask import Blueprint, request
import math

from services.cache import Cache
from services.database import Database
from utils.responses import success, error

contrib_bp = Blueprint('contrib_bp', __name__)

# Standardized Status Enums
STATUS_ARRIVED = "arrived"
STATUS_NOT_ARRIVED = "not-arrived"
STATUS_DEPARTED = "departed"
STATUS_PASSED_BY = "passed-by"
STATUS_ARRIVING = "arriving"

VALID_STATUSES = {STATUS_ARRIVED, STATUS_NOT_ARRIVED, STATUS_DEPARTED, STATUS_PASSED_BY, STATUS_ARRIVING}


def _verify_location(stop_id: int, user_lat: float, user_lon: float) -> bool:
    """
    Verifies if the user's coordinates are within 50 meters of the stop's PostGIS geometry.
    Relies on a database RPC call for PostGIS distance calculation.
    """
    if not user_lat or not user_lon:
        return False
        
    stop_record = Database.select("stops", filters={"id": stop_id}, single=True)

    coords = stop_record.get("geom", {}).get("coordinates", [])
    stop_lon, stop_lat = coords if len(coords) >= 2 else (None, None)
    # Earth radius in meters
    R = 6371000  
    
    phi1 = math.radians(user_lat)
    phi2 = math.radians(stop_lat)
    delta_phi = math.radians(stop_lat - user_lat)
    delta_lambda = math.radians(stop_lon - user_lon)
    
    a = (math.sin(delta_phi / 2) ** 2 + 
         math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2)
         
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    distance = R * c
    
    return distance <= 80


def _calculate_and_update_forward_stops(cached_data: dict, current_stop_id: int, reported_status: str, reported_time: datetime, delay_minutes: int):
    """
    Updates the bus's curr_info and ripples the delay forward to all subsequent stops,
    leaving default_time untouched as requested.
    """
    route_info = cached_data.get("route_info", {})
    stops = route_info.get("stops", [])
    
    passed_current_stop = False
    current_stop_name = None
    current_geom = None

    for stop in stops:
        if stop["stop_id"] == current_stop_id:
            passed_current_stop = True
            current_stop_name = stop.get("stop_name")
            current_geom = stop.get("geom")
            stop["today_reached_time"] = reported_time.strftime("%H:%M:%S") if reported_status in [STATUS_ARRIVED, STATUS_DEPARTED] else None
            
        if passed_current_stop:
            # Apply the delay to the current and all forward stops
            stop["delayed_by"] = delay_minutes

    # Update the curr_info block matching the structure from eta_engine.py
    cached_data["curr_info"] = {
        "geom": current_geom,
        "last_updated_time": reported_time.isoformat(),
        "stop_name": current_stop_name,
        "verified": True,
        "verified_by": "user",  # Ideally inject role here
        "verified_person_id": None, # Ideally inject user_id here
        "status": reported_status,
        "delayed_by": delay_minutes
    }

    return cached_data


@contrib_bp.route('/api/contribution', methods=['POST'])
def process_contribution():
    # payload = request.get_json(silent=True) or {}
    payload = request.get_json(silent=True) or {}

    # print(payload, type(payload))
    
    # Extract payload
    bus_number = payload.get("bus_number")
    stop_id = payload.get("stop_id")
    reported_status = payload.get("status")
    user_lat = payload.get("lat")
    user_lon = payload.get("lon")
    curr_req_time_str = payload.get("curr_req_time") # Format: "HH:MM:SS"

    # 1. Validate Input 
    if reported_status not in VALID_STATUSES:
        return error(message=f"Invalid status. Must be one of {VALID_STATUSES}", status=400)


    # 2. Verify Location (80m bounds)
    if not _verify_location(stop_id, user_lat, user_lon):
        return error(message="Verification failed: Location is not within 50m of the stop.", status=403)
    

    # 3. Retrieve Live State from Cache
    cache_key = f"bus:{bus_number}"
    cached_raw = Cache.get(cache_key)

    print(cache_key, cached_raw)
    
    if not cached_raw:
        # If the bus isn't in Redis, the system hasn't initialized its live state today.
        # In a full flow, you might call the get_bus_eta() logic here to warm the cache.
        return error(message="Bus is not currently active or tracked in the system.", status=404)


    cached_data = json.loads(cached_raw)
    stops = cached_data.get("route_info", {}).get("stops", [])
    
    # Find the target stop's default time
    target_stop = next((s for s in stops if s["stop_id"] == stop_id), None)
    if not target_stop:
        return error(message="Stop not found on this bus's current route.", status=404)

    

    # 4. Compare Times
    curr_req_time = datetime.strptime(curr_req_time_str, "%H:%M:%S").time()
    default_time = datetime.strptime(target_stop["default_time"], "%H:%M:%S").time()

    if curr_req_time > default_time:
        current_bus_status = cached_data.get("curr_info", {}).get("status")

        target_stop_order = target_stop.get('stop_order')
        curr_stop_order = cached_data.get("curr_info", {}).get("stop_order")
        curr_stop_order_verified = cached_data.get("curr_info", {}).get("verified")

        # 
        if curr_stop_order < target_stop_order and curr_stop_order_verified==True:
            return error(message="Your stop contribution is not valid now.", status=404)

        
        # 5. Check if state actually requires changing
        if current_bus_status == reported_status and curr_stop_order_verified==True:
            return success(message="Contribution acknowledged. Bus status is already up to date.", data=cached_data)
    
        
        # 6. Calculate Delay
        req_dt = datetime.combine(datetime.today(), curr_req_time)
        def_dt = datetime.combine(datetime.today(), default_time)
        delay_minutes = int((req_dt - def_dt).total_seconds() / 60) + 2 # adding 2min extra
        
        # 7. Apply Updates
        reported_datetime = datetime.now() # Use actual server time for the timestamp
        cached_data = _calculate_and_update_forward_stops(
            cached_data=cached_data,
            current_stop_id=stop_id,
            reported_status=reported_status,
            reported_time=reported_datetime,
            delay_minutes=delay_minutes if delay_minutes > 0 else 0
        )
        
        # 8. Persist back to Redis (600 seconds expiration)
        Cache.set(cache_key, json.dumps(cached_data), ex=600)

        
        # Note: A background worker (e.g., Celery/BullMQ) should be triggered here 
        # to asynchronously write this contribution event to the PostgreSQL database.
        
        return success(message="Contribution processed and ETA updated.", data=cached_data)


    else:
        # If the user reports before the default time, logic diverges (e.g., bus is early).
        # We handle this based on status (e.g., bus actually arrived early).
        if reported_status == STATUS_ARRIVED:
            reported_datetime = datetime.now()
            cached_data = _calculate_and_update_forward_stops(
                cached_data=cached_data,
                current_stop_id=stop_id,
                reported_status=reported_status,
                reported_time=reported_datetime,
                delay_minutes=0  # Bus is early, no delay to ripple
            )
            Cache.set(cache_key, json.dumps(cached_data), ex=600)
    
            return success(message="Bus arrived early. Status updated.", data=cached_data)
    
            
        return success(message="Time is prior to default time. No delay updates required.")
