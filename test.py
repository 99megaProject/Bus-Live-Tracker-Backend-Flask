import requests
import time
import random
from datetime import datetime

# Configuration
BASE_URL = "http://127.0.0.1:5000"
BUS_NUMBER = "HP12G5301"
STOP_ID = 14 # Replace with a valid stop_id from your database
USER_LAT = 30.75649643428508 # Replace with coordinates within 80m of the stop
USER_LON = 76.90470947992625

def test_bus_tracker_workflow():
    print(f"--- Starting Simulation for Bus {BUS_NUMBER} ---")

    # Step 1: Hit ETA chart and curr_info to check bus location
    print("\n1. Fetching ETA Chart and Current Info...")
    chart_res = requests.get(f"{BASE_URL}/api/bus/chart/{BUS_NUMBER}")
    if chart_res.status_code == 200:
        data = chart_res.json().get("data", {})
        curr_info = data.get("curr_info", {})
        print(f"Current Bus Status: {curr_info.get('status')} at Stop: {curr_info.get('stop_name')}")
    else:
        print("Failed to fetch ETA chart:", chart_res.text)

    # Fetch dedicated current info endpoint
    curr_res = requests.get(f"{BASE_URL}/api/bus-curr-info/{BUS_NUMBER}")
    if curr_res.status_code == 200:
        print("Current Info fetched successfully.")

    # Step 2: User contributes that the bus has "not-arrived"
    # This adds a 2-minute delay and ripples updates to forward stops[cite: 1]
    print("\n2. Contributing 'not-arrived' status...")
    not_arrived_payload = {
        "bus_number": BUS_NUMBER,
        "stop_id": STOP_ID,
        "status": "not-arrived", # Must match VALID_STATUSES[cite: 1]
        "lat": USER_LAT,
        "lon": USER_LON,
        "curr_req_time": datetime.now().isoformat()
    }
    
    contrib_res = requests.post(f"{BASE_URL}/api/contribution", json=not_arrived_payload)
    print("Contribution Response:", contrib_res.json())

    # Step 3: Trigger `contribution-next` polling in 1m to 1m 5s intervals
    print("\n3. Starting `contribution-next` polling loop...")
    polling = True
    poll_count = 0
    max_polls = 3 # Limiting loop for simulation purposes
    
    while polling and poll_count < max_polls:
        sleep_time = random.uniform(65, 70)
        print(f"Waiting {sleep_time:.2f} seconds before next poll...")
        time.sleep(sleep_time)
        
        poll_count += 1
        print(f"Poll #{poll_count}...")
        
        next_payload = {
            "bus_number": BUS_NUMBER,
            "stop_id": STOP_ID,
            "lat": USER_LAT,
            "lon": USER_LON
        }
        
        next_res = requests.post(f"{BASE_URL}/api/contribution-next", json=next_payload)
        next_data = next_res.json()
        print("Polling Response:", next_data)
        
        # Check if the backend instructs us to terminate 
        # (e.g., if user moves > 150m away from the stop[cite: 1])
        terminate_flag = next_data.get("data", {}).get("terminate", False)
        if terminate_flag:
            print("Backend requested termination. User assumed boarded[cite: 1]. Breaking loop.")
            polling = False
            break

    # Step 4: User boards the bus and manually contributes "arrived"
    if polling: # If loop didn't break from distance geofencing
        print("\n4. Bus reached! Contributing 'arrived' status to end tracking...")
        arrived_payload = {
            "bus_number": BUS_NUMBER,
            "stop_id": STOP_ID,
            "status": "arrived", # Updates today_reached_time to current time[cite: 1]
            "lat": USER_LAT,
            "lon": USER_LON,
            "curr_req_time": "15:18:20"

        }
        
        final_res = requests.post(f"{BASE_URL}/api/contribution", json=arrived_payload)
        print("Final Contribution Response:", final_res.json())

if __name__ == "__main__":
    test_bus_tracker_workflow()