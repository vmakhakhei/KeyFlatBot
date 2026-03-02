import requests
import json
import os

BASE_URL = "https://api.kufar.by/search-api/v2/search/rendered-paginated"
HEADERS = {
    "Referer": "https://re.kufar.by/",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "X-Segmentation": "routing=web_re;platform=web;application=ad_view",
}

def test_geo_params(params, name):
    print(f"Testing {name} with params: {params}")
    try:
        r = requests.get(BASE_URL, params=params, headers=HEADERS, timeout=15)
        print(f"Status: {r.status_code}, URL: {r.url}")
        if r.status_code == 200:
            data = r.json()
            total = data.get("total", 0)
            ads_count = len(data.get("ads", []))
            print(f"Found {ads_count} ads (Total: {total})")
            
            # Check if ads in response have coords
            if ads_count > 0:
                first_ad = data["ads"][0]
                # Look for coords in ad_parameters or top level
                has_coords = "coordinates" in first_ad or "lat" in first_ad
                # Check ad_parameters
                ad_params = first_ad.get("ad_parameters", [])
                param_coords = any(p.get("pu") in ["coordinates", "lat", "lon"] for p in ad_params)
                print(f"Has coords in top level: {has_coords}, in ad_params: {param_coords}")
                
            return {
                "name": name,
                "url": r.url,
                "status": r.status_code,
                "ads_count": ads_count,
                "total": total,
                "has_coords": has_coords or param_coords if ads_count > 0 else False
            }
        else:
            print(f"Failure: {r.text[:200]}")
            return {"name": name, "url": r.url, "status": r.status_code, "error": r.text[:200]}
    except Exception as e:
        print(f"Exception: {e}")
        return {"name": name, "error": str(e)}

results = []

# BBox for a small area in Minsk (near Victory Square)
# [lon_min, lat_min, lon_max, lat_max]
minsk_box = "27.56,53.89,27.59,53.91"
# gbx format: b:lon_min,lat_min,lon_max,lat_max
gbx_val = f"b:{minsk_box}"

common_params = {"cat": "1010", "typ": "sell", "cur": "USD", "lang": "ru", "size": "10"}

# Test 1: gbx (from Step 1)
results.append(test_geo_params({**common_params, "gbx": gbx_val}, "gbx_param"))

# Test 2: standard bbox
results.append(test_geo_params({**common_params, "bbox": minsk_box}, "bbox_param"))

# Test 3: bounds
results.append(test_geo_params({**common_params, "bounds": minsk_box}, "bounds_param"))

# Test 4: lat/lon (center)
results.append(test_geo_params({**common_params, "lat": "53.90", "lon": "27.57", "r": "1000"}, "lat_lon_radius"))

# Test 5: coordinates in ad_parameters?
# Just a normal search to see if rendered-paginated returns coords at all
results.append(test_geo_params({**common_params, "gtsy": "country-belarus~province-minsk~locality-minsk"}, "normal_search"))

with open("kufar_investigation/minsk/api_tests.json", "w") as f:
    json.dump(results, f, indent=2)
