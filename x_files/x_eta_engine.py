import json
from datetime import datetime, timedelta
from flask import Blueprint

# Internal modules based on provided source files


from services.cache import Cache
from services.database import Database, DatabaseError
from services.auth_service import AuthService
from utils.decorators import admin_required, student_required
from utils.responses import success, error
from utils.cookies import set_auth_cookie, clear_auth_cookie
from utils.eta_helper import time_diff_minutes,parse_supabase_time,get_journey_status

eta_bp = Blueprint('eta_bp', __name__)


def __calculate_curr_eta(stops):
 # 7. Formulate Current Location Heuristics (Since live data wasn't in cache)
    # current_time_str = datetime.now().strftime("%H:%M:%S")

    # print("this is in the stop", type(stops), stops)

    print("inside calc")
    current_time_str = datetime.now().replace(hour=8, minute=10, second=0, microsecond=0).strftime("%H:%M:%S")
    last_passed_stop = None
    last_passed_stop_name = None
    last_passed_stop_order = -1
    last_passed_stop_default_itme = None

    next_stop_name = None

    for idx, stop in enumerate(stops):
        # Assuming default_time is returned as a string format "HH:MM:SS" from Supabase
        if stop["default_time"] and str(stop["default_time"]) <= current_time_str:
            last_passed_stop = stop
            last_passed_stop_name = stop['stop_name']
            last_passed_stop_order = stop['stop_order']
            last_passed_stop_default_itme= stop['default_time']

            if idx < len(stop)-1: next_stop_name = stops[idx+1].get('stop_name')
            break


    
    if last_passed_stop:

        # if str(stop["default_time"]) - current_time_str > timedelta(minutes=1):

        stop_time = datetime.strptime(str(stop["default_time"]), "%H:%M:%S")
        current_time = datetime.strptime(current_time_str, "%H:%M:%S")

        if stop_time - current_time > timedelta(minutes=1):
    # your code
        # if parse_supabase_time(stop["default_time"]) 
            this_time = parse_supabase_time(last_passed_stop['default_time'])
            print("this time : ", type(this_time), this_time)

            print("in_btw_dist:", type(last_passed_stop['in_btw_dist']))
            print("in_btw_time:", type(last_passed_stop['in_btw_time']))
            print("this_time:", type(this_time))
            print("last_passed_stop_name:", type(last_passed_stop_name))
            print("next_stop_name:", type(next_stop_name))


            status = get_journey_status(last_passed_stop['in_btw_dist'], last_passed_stop['in_btw_time'],this_time, last_passed_stop_name, next_stop_name) 
            # or  "departured"

        print(status)
        current_geom = last_passed_stop["geom"]
    else:
        status = "not-reached"
        current_geom = None

    curr_info = {
        "geom": current_geom, 
        "last_updated_time": datetime.now().isoformat(),
        "stop_name" : last_passed_stop_name,
        "stop_order": last_passed_stop_order,
        "verified": False,
        "verified_by": "system",
        "verified_person_id": None,
        "status": status,
        "next_stop_name" : next_stop_name,
        "delayed_by": 0,
        "default_time": last_passed_stop_default_itme
    }

    return curr_info


@eta_bp.route('/api/eta/bus/<string:bus_number>', methods=['GET'])
def get_bus_eta(bus_number: str):
    """
    Fetches the live ETA and route information for a specific bus number.
    Returns cached data if available; otherwise falls back to the database.
    """
    cache_key = f"bus:{bus_number}"
    
    # 1. Check Redis Cache
    cached_data = Cache.get(cache_key)
    # print(type(cached_data),cached_data)
    if cached_data:
        cached_data = json.loads(cached_data)
        # print(type(cached_data), cached_data)
        curr_info = __calculate_curr_eta(cached_data.get('route_info',{}).get('stops', {}))

        # print(curr_info, type(curr_info))

        # Assemble Final Payload
        final_payload = {
            "route_info": cached_data['route_info'],
            "curr_info": curr_info
        }
        Cache.set(cache_key, json.dumps(final_payload), ex=600)

        return success(message="Fetched from cache", data=final_payload)

    # 2. Fetch Bus Record to get current_route_id
    bus_record = Database.select("buses", filters={"bus_number": bus_number}, single=True)
    # print(bus_record)
    
    if not bus_record:
        return error(message="Bus not found", status=404)
        
    route_id = bus_record.get("current_route_id")
    if not route_id:
        return error(message="Bus is not currently assigned to an active route", status=400)

    # 3. Fetch Route Name
    route_record = Database.select("routes", filters={"id": route_id}, columns="id, name", single=True)
    route_name = route_record.get("name") if route_record else None

    # 4. Fetch Route Stops (In Order)
    route_stops = Database.select("route_stops", filters={"route_id": route_id}, order_by="stop_order")
    # print(route_stops)
    
    if not route_stops:
        return error(message="No stops found for this route", status=404)

    # 5. Bulk Fetch Stop Details (name, geom) to avoid N+1 queries
    stop_ids = [stop["stop_id"] for stop in route_stops]
    stops_data = Database.select_in("stops", column="id", values=stop_ids, columns="id, name, geom")
    
    # Map stop data for quick O(1) lookup
    stops_map = {s["id"]: s for s in stops_data}

    # 6. Assemble the Formatted Route Info
    # print("len " , len(route_stops))
    formatted_stops = []
    for idx,stop in enumerate(route_stops):
        stop_detail = stops_map.get(stop["stop_id"], {})
        
        formatted_stops.append({
            # "route_id": stop["route_id"],
            "stop_id": stop["stop_id"],
            "stop_name": stop_detail.get("name"),
            "geom": stop_detail.get("geom"),
            "dist_from_start_m": stop["dist_from_start_m"],
            "stop_order": stop["stop_order"],
            "default_time": stop["default_time"],
            "today_reached_time": None,  # Not reached yet by default
            "delayed_by": 0              # Default delay in minutes
        })

        # print("idx : ", idx ,  route_stops[idx].get('dist_from_start_m') , type(route_stops[idx].get('dist_from_start_m')) , type(formatted_stops[-1].get('dist_from_start_m')) )
        if idx < (len(route_stops) -1) :
            formatted_stops[-1]["in_btw_dist"] =  route_stops[idx+1].get('dist_from_start_m') - formatted_stops[-1].get('dist_from_start_m')

            time1_str = formatted_stops[-1].get('default_time')
            time2_str = route_stops[idx+1].get('default_time')
          
            formatted_stops[-1]["in_btw_time"] = time_diff_minutes(time1_str,time2_str)
        else :
            formatted_stops[-1]["in_btw_dist"] =  None
            formatted_stops[-1]["in_btw_time"] =  None


    route_info = {
        "route_id": route_id,
        "route_name": route_name,
        "stops": formatted_stops
    }

    curr_info = __calculate_curr_eta(formatted_stops)
    # Assemble Final Payload
    final_payload = {
        "route_info": route_info,
        "curr_info": curr_info
    }

    # 8. Save to Cache with 60-second expiration
    Cache.set(cache_key, json.dumps(final_payload), ex=600)

    # 9. Return Uniform Success Response
    return success(message="Fetched ETA successfully", data=final_payload)




