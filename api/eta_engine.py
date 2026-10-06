import json
from datetime import datetime, timedelta
from flask import Blueprint

from services.cache import Cache
from services.database import Database
from utils.responses import success, error
from utils.eta_helper import time_diff_minutes, parse_supabase_time, get_journey_status, __calculate_curr_eta ,get_curr_info

eta_bp = Blueprint('eta_bp', __name__)

# def __calculate_curr_eta(stops):
#     # current_time = datetime.now()
#     current_time = datetime.now().replace(
#     hour=8,
#     minute=8,
#     second=0,
#     )


#     last_passed_stop = None
#     last_passed_stop_name = None
#     last_passed_stop_order = -1
#     last_passed_stop_default_time = None
#     next_stop_name = None
#     next_stop_default_time = None
#     next_stop_delayed = 0

#     for idx, stop in enumerate(stops):
#         # Always convert Supabase string to a real datetime object for today
#         stop_time = parse_supabase_time(stop.get("default_time"))
#         stop_time = stop_time + timedelta(minutes=stop.get('delayed_by'))
        
#         # If the stop's scheduled time has passed
#         if stop_time and stop_time <= current_time:
#             last_passed_stop = stop
#             last_passed_stop_name = stop.get('stop_name')
#             last_passed_stop_order = stop.get('stop_order')
#             last_passed_stop_default_time = stop.get('default_time')

#             if idx < len(stops) - 1: 
#                 next_stop_name = stops[idx+1].get('stop_name')
#                 next_stop_default_time = stops[idx+1].get('default_time')
#                 next_stop_delayed= stops[idx+1].get('delayed_by')

            
#         else:
#             # Assuming stops are ordered, break as soon as we hit a future stop
#             break

#     status = "not-reached"
#     current_geom = None

#     if last_passed_stop:
#         current_geom = last_passed_stop.get("geom")
#         this_time = parse_supabase_time(last_passed_stop_default_time)

#         # Check if more than 1 minute has passed since departure
#         if current_time - this_time > timedelta(minutes=1):
#             dist = last_passed_stop.get('in_btw_dist')
#             time_val = last_passed_stop.get('in_btw_time')
            
#             status = get_journey_status(
#                 dist_m=dist, 
#                 time_min=time_val, 
#                 default_time=this_time, 
#                 curr_stop_name=last_passed_stop_name, 
#                 next_stop_name=next_stop_name
#             )
#         else:
#             status =  f"departed {last_passed_stop_name}"
#     else : return None

#     curr_info = {
#         "geom": current_geom, 
#         "last_updated_time": current_time.isoformat(),
#         "stop_name": last_passed_stop_name,
#         "stop_order": last_passed_stop_order,
#         "verified": False,
#         "verified_by": "system",
#         "verified_person_id": None,
#         "status": status,
#         "next_stop_name": next_stop_name,
#         "in_btw_dist" : last_passed_stop.get('in_btw_dist'),
#         "time_taken" : last_passed_stop.get('in_btw_time'),
#         "next_stop_default_time" : next_stop_default_time, 
#         "next_stop_delayed" : next_stop_delayed,
#         "delayed_by": 0,
#         "default_time": last_passed_stop_default_time
#     }

#     return curr_info



@eta_bp.route('/api/bus/chart/<string:bus_number>', methods=['GET'])  # /bus/chart or /eta/chart
def get_bus_eta(bus_number: str):
    cache_key = f"bus:{bus_number}"
    
    cached_data = Cache.get(cache_key)
    if cached_data:
        cached_data = json.loads(cached_data)
        curr_info = get_curr_info(bus_number, cached_data)

        final_payload = {
            "route_info": cached_data['route_info'],
            "curr_info": curr_info
        }
       
        if curr_info is None:
            return error(message="Something went wrong", status=404)
        
        return success(message="Fetched ETA successfully", data=final_payload)


    # hitting only once per day 

    bus_record = Database.select("buses", filters={"bus_number": bus_number}, single=True)
    if not bus_record:
        return error(message="Bus not found", status=404)
        
    route_id = bus_record.get("current_route_id")
    if not route_id:
        return error(message="Bus is not currently assigned to an active route", status=400)

    route_record = Database.select("routes", filters={"id": route_id}, columns="id, name", single=True)
    route_name = route_record.get("name") if route_record else None

    route_stops = Database.select("route_stops", filters={"route_id": route_id}, order_by="stop_order")
    if not route_stops:
        return error(message="No stops found for this route", status=404)

    stop_ids = [stop["stop_id"] for stop in route_stops]
    stops_data = Database.select_in("stops", column="id", values=stop_ids, columns="id, name, geom")
    stops_map = {s["id"]: s for s in stops_data}

    formatted_stops = []
    for idx, stop in enumerate(route_stops):
        stop_detail = stops_map.get(stop["stop_id"], {})
        
        formatted_stops.append({
            "stop_id": stop["stop_id"],
            "stop_name": stop_detail.get("name"),
            "geom": stop_detail.get("geom"),
            "dist_from_start_m": stop["dist_from_start_m"],
            "stop_order": stop["stop_order"],
            "default_time": str(stop["default_time"]) if stop["default_time"] else None,
            "today_reached_time": None, 
            "delayed_by": 0             
        })

        if idx < (len(route_stops) - 1):
            next_dist = route_stops[idx+1].get('dist_from_start_m')
            curr_dist = formatted_stops[-1].get('dist_from_start_m')
            
            # Safe subtraction for distances
            if next_dist is not None and curr_dist is not None:
                formatted_stops[-1]["in_btw_dist"] = next_dist - curr_dist
            else:
                formatted_stops[-1]["in_btw_dist"] = 0

            time1_str = str(formatted_stops[-1].get('default_time'))
            time2_str = str(route_stops[idx+1].get('default_time'))
            formatted_stops[-1]["in_btw_time"] = time_diff_minutes(time1_str, time2_str)
        else:
            formatted_stops[-1]["in_btw_dist"] = None
            formatted_stops[-1]["in_btw_time"] = None

    route_info = {
        "route_id": route_id,
        "route_name": route_name,
        "stops": formatted_stops
    }

    curr_info = __calculate_curr_eta(formatted_stops)
    if not curr_info:
        return error(message="Bus has not start yet", status=404)
    
    final_payload = {
        "route_info": route_info,
        "curr_info": curr_info
    }

    Cache.set(cache_key, json.dumps(final_payload), ex=3600)
    return success(message="Fetched ETA successfully", data=final_payload)





@eta_bp.route('/api/bus-curr-info/<string:bus_number>', methods=['GET'])  # /bus/chart or /eta/chart
def get_bus_curr_info(bus_number: str):
    res = get_curr_info(bus_number)

    if res is None:
        return error(message="Something went wrong", status=404)
    
    return success(message="Fetched ETA successfully", data=res)
