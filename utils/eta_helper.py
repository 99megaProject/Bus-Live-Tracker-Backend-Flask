import json
from datetime import datetime, timedelta

from services.cache import Cache

def parse_supabase_time(time_str: str) -> datetime | None:
    """
    Converts Supabase time string (HH:MM:SS) into a full datetime object for TODAY.
    This prevents the '1900-01-01' bug when doing timedelta math.
    """
    if not time_str:
        return None
    
    # Parse just the time portion
    parsed_time = datetime.strptime(str(time_str), "%H:%M:%S").time()
    
    # Combine with today's date so math against datetime.now() works perfectly
    return datetime.combine(datetime.today(), parsed_time)


def time_diff_minutes(time1_str: str, time2_str: str) -> float:
    t1 = parse_supabase_time(time1_str)
    t2 = parse_supabase_time(time2_str)
    
    if not t1 or not t2:
        return 0.0
        
    return (t2 - t1).total_seconds() / 60.0



# current_time = datetime.now().replace(hour=8, minute=21)


def get_journey_status(dist_m: float, time_min: float, default_time: datetime, curr_stop_name: str, next_stop_name: str) -> str:
    if not default_time:
        return "status unknown"

    print(dist_m,time_min,default_time,curr_stop_name,next_stop_name)

    # 1. Calculate elapsed time in minutes
    current_time = datetime.now()
    # current_time = datetime.now().replace(hour=8, minute=21)

    time_diff = current_time - default_time
    elapsed_time_min = time_diff.total_seconds() / 60.0
    
    # Ensure elapsed time isn't negative if departing early
    elapsed_time_min = max(0, elapsed_time_min)

    # 2. Calculate speed (Meters per Minute)
    # Default to 0 if time_min is missing or 0 to prevent division by zero errors
    speed = (dist_m / time_min) if time_min and time_min > 0 else 0
    
    # 3. Calculate covered and uncovered distance
    covered_dist = speed * elapsed_time_min
    uncovered_dist = (dist_m or 0) - covered_dist
    
    # Prevent negative uncovered distance if delayed past expected arrival
    uncovered_dist = max(0, uncovered_dist)
    
    # 4. Format the distance
    if uncovered_dist >= 1000:
        km_dist = uncovered_dist / 1000
        formatted_dist = f"{km_dist:.1f}".rstrip('0').rstrip('.') + "km"
    else:
        rounded_m = int(round(uncovered_dist / 100.0) * 100)
        formatted_dist = f"{rounded_m}m"

    # 5. Determine the output string
    if elapsed_time_min < 1:
        return f"departed {curr_stop_name}"
    elif not next_stop_name:
        return f"arrived at {curr_stop_name}"
    elif  formatted_dist=='0m':
        return f"arrived at {next_stop_name}"
    else:
        return f"{formatted_dist} to {next_stop_name}"
    












# default_time = datetime.now().replace(
#     hour=8,
#     minute=5,
#     second=0,
#     microsecond=0
# )

# status = get_journey_status(
#     dist_m=3750,
#     time_min=8,  # replace with your actual travel time
#     default_time=default_time,
#     curr_stop_name="Current Stop",
#     next_stop_name="Next Stop"
# )

# print(status)



def __calculate_curr_eta(stops,existing_curr_info=None):
    print("current testing...")
    current_time = datetime.now()
    # Testing override:
    # current_time = datetime.now().replace(hour=8, minute=21)

    last_passed_stop = None
    last_passed_stop_name = None
    last_passed_stop_order = -1
    last_passed_stop_default_time = None
    next_stop_name = None
    next_stop_default_time = None
    next_stop_delayed = 0

    for idx, stop in enumerate(stops):
        # 1. Parse the Supabase string into a today-anchored datetime[cite: 6]
        stop_time = parse_supabase_time(stop.get("default_time"))
        
        if not stop_time:
            continue
            
        # 2. APPLY DELAY: Shift the expected time into the future based on live data
        stop_time = stop_time + timedelta(minutes=stop.get('delayed_by', 0))
        
        # 3. Check if the stop's scheduled (and delayed) time has passed
        if stop_time <= current_time:
            last_passed_stop = stop
            last_passed_stop_name = stop.get('stop_name')
            last_passed_stop_order = stop.get('stop_order')
            last_passed_stop_default_time = stop.get('default_time')

            if idx < len(stops) - 1: 
                next_stop_name = stops[idx+1].get('stop_name')
                next_stop_default_time = stops[idx+1].get('default_time')
                next_stop_delayed = stops[idx+1].get('delayed_by', 0)
        else:
            # Assuming stops are ordered, break as soon as we hit a future stop
            break

    status = "not-reached"
    current_geom = None

    if last_passed_stop:
        current_geom = last_passed_stop.get("geom")
        this_time = parse_supabase_time(last_passed_stop_default_time)

        if this_time:
            # Ensure we also add the delay to the anchor time used for speed math
            this_time = this_time + timedelta(minutes=last_passed_stop.get('delayed_by', 0))
            
            # Check if more than 1 minute has passed since departure
            if current_time - this_time > timedelta(minutes=1):
                dist = last_passed_stop.get('in_btw_dist')
                time_val = last_passed_stop.get('in_btw_time')
                
                status = get_journey_status(
                    dist_m=dist, 
                    time_min=time_val, 
                    default_time=this_time, 
                    curr_stop_name=last_passed_stop_name, 
                    next_stop_name=next_stop_name
                )
            else:
                status = f"Departed {last_passed_stop_name}"

        # --- ADD THIS CARRY-OVER LOGIC ---
        is_verified = False
        verified_by = "system"
        
        if existing_curr_info and existing_curr_info.get("verified"):
            # If the bus hasn't advanced past the stop the user verified, keep their data
            if existing_curr_info.get("stop_order") == last_passed_stop_order:
                status = existing_curr_info.get("status")
                is_verified = True
                verified_by = existing_curr_info.get("verified_by")
    else:
        return None

    curr_info = {
        "geom": current_geom, 
        "last_updated_time": current_time.isoformat(),
        "stop_name": last_passed_stop_name,
        "stop_order": last_passed_stop_order,
        "verified": False,
         "verified": is_verified,               # Updated
        "verified_by": verified_by,
        "status": status,
        "next_stop_name": next_stop_name,
        "in_btw_dist": last_passed_stop.get('in_btw_dist'),
        "time_taken": last_passed_stop.get('in_btw_time'),
        "next_stop_default_time": next_stop_default_time, 
        "next_stop_delayed": next_stop_delayed,
        "delayed_by": last_passed_stop.get('delayed_by', 0),
        "default_time": last_passed_stop_default_time
    }

    return curr_info


def get_curr_info(bus_id: str, cache_data: dict = None):
    """
    Retrieves current bus info. Uses a fast-path to just update the text if the bus 
    hasn't breached its next stop ETA, saving CPU cycles.
    """
    cache_key = f"bus:{bus_id}"

    print("from cached fn")
    
    # 1. Fetch from Redis if not provided[cite: 1]
    if cache_data is None:
        raw_data = Cache.get(cache_key)
        if not raw_data:
            return None
        cache_data = json.loads(raw_data)
        
    curr_info = cache_data.get("curr_info", {})
    stops = cache_data.get("route_info", {}).get("stops", [])
    
    if not stops:
        return None

    current_time = datetime.now()
    # current_time = datetime.now().replace(hour=8, minute=21)

    
    # 2. Fast Path: Check if the current state is still valid
    if curr_info and curr_info.get("next_stop_default_time"):
        next_time = parse_supabase_time(curr_info["next_stop_default_time"])
        delayed_mins = curr_info.get("next_stop_delayed", 0)
        print("nested 1")
        if next_time:
            # Determine exactly when the bus should hit the next stop
            expected_arrival = next_time + timedelta(minutes=delayed_mins)
            
            if current_time <= expected_arrival:
                print("nested 2")
                
                # Bus is still in transit on the expected leg. 
                # Just recalculate the dynamic text (e.g., "1.2km to X") without looping stops.
                curr_stop_time = parse_supabase_time(curr_info.get("default_time"))
                
                if curr_stop_time:
                    print("nested 3")
                    # curr_stop_time = curr_stop_time + timedelta(minutes=curr_info.get("delayed_by", 0))
                    
                    dist = curr_info.get('in_btw_dist')
                    time_val = curr_info.get('time_taken') # + curr_info.get("delayed_by", 0)
                    
                    if dist and time_val:
                        print("nested 4")
                        print(curr_info.get("status"))

                        if curr_info.get("verified") and "Approching" in curr_info.get("status") :
                            # Keep the user's verified status intact
                            print("keep in intected")
                            return curr_info 
                        else:
                            # Update the distance/time string[cite: 6]
                            print("nested 6")
                            new_status = get_journey_status(
                                dist_m=dist,
                                time_min=time_val,
                                default_time=curr_stop_time,
                                curr_stop_name=curr_info.get('stop_name'),
                                next_stop_name=curr_info.get('next_stop_name')
                            )
                            
                            curr_info["status"] = new_status
                            curr_info["last_updated_time"] = current_time.isoformat()
                            return curr_info

    # 3. Slow Path: If the bus breached the expected arrival time, recalculate the whole state
    print("before _calc_curr_eta calling")
    new_curr_info = __calculate_curr_eta(stops, existing_curr_info=curr_info)
    
    if new_curr_info:
        # Update the payload and write back to Redis[cite: 1]
        cache_data["curr_info"] = new_curr_info
        Cache.set(cache_key, json.dumps(cache_data), ex=3600)
        
    return new_curr_info