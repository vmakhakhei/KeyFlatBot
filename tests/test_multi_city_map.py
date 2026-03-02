import requests
import json
import os

MAP_URL = "https://api.kufar.by/search-api/v2/search/map/over"
HEADERS = {
    "Referer": "https://re.kufar.by/",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "X-Segmentation": "routing=web_re;platform=web;application=ad_view",
}

def test_city_map(city_name, lon_min, lat_min, lon_max, lat_max):
    gbx = f"b:{lon_min},{lat_min},{lon_max},{lat_max}"
    params = {
        "cat": "1010",
        "typ": "sell",
        "cur": "USD",
        "lang": "ru",
        "gbx": gbx,
        "size": "100"
    }
    print(f"Testing map for {city_name} with gbx={gbx}...")
    try:
        r = requests.get(MAP_URL, params=params, headers=HEADERS, timeout=15)
        print(f"Status: {r.status_code}")
        if r.status_code == 200:
            data = r.json()
            ads_count = len(data.get("ads", []))
            print(f"Found {ads_count} ads on map for {city_name}")
            
            os.makedirs(f"kufar_investigation/{city_name}", exist_ok=True)
            with open(f"kufar_investigation/{city_name}/map_search.response.json", "w") as f:
                json.dump(data, f, indent=2)
            with open(f"kufar_investigation/{city_name}/map_search.request.txt", "w") as f:
                f.write(f"URL: {r.url}\nMethod: GET\n")
            return ads_count
        else:
            print(f"Failure: {r.text[:200]}")
    except Exception as e:
        print(f"Exception: {e}")
    return 0

# Test Baranovichi
test_city_map("baranovichi", 25.90, 53.05, 26.15, 53.20)

# Test Brest
test_city_map("brest", 23.60, 52.05, 23.85, 52.15)

# Test Grodno
test_city_map("grodno", 23.75, 53.60, 23.95, 53.75)

# Test Gomel
test_city_map("gomel", 30.85, 52.35, 31.10, 52.50)
