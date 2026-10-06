import requests

# Adjust the base URL and endpoint prefix to match your blueprint registration
url = "http://localhost:5000/api/admin/setup-root"

payload = {
    "setup_key": "replace-with-a-strong-one-time-secret",  # Must match ROOT_ADMIN_SETUP_KEY in .env
    "name": "Sandeep Kumar",
    "email": "sandeepxt99@gmail.com",
    "password": "Sand123",
    "phone" : 7027681981
}

headers = {"Content-Type": "application/json"}

# try:
#     response = requests.post(url, json=payload, headers=headers)
    
#     print(f"Status Code: {response.status_code}")
#     print("Response Body:", response.json())

# except requests.exceptions.RequestException as e:
#     print(f"Request failed: {e}")