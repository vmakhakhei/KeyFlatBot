import requests
import json

BASE_URL = "https://api.kufar.by/search-api/v2/search/rendered-paginated"
HEADERS = {
    "Referer": "https://re.kufar.by/",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "X-Segmentation": "routing=web_re;platform=web;application=ad_view",
}

common_params = {"cat": "1010", "typ": "sell", "cur": "USD", "lang": "ru", "size": "10"}

def test_filtering():
    # Large box covering most of Minsk
    large_gbx = "b:27.40,53.80,27.80,54.00"
    # Small box covering a specific neighborhood (Urucha)
    small_gbx = "b:27.65,53.94,27.70,53.96"
    
    print("Testing large box...")
    r_large = requests.get(BASE_URL, params={**common_params, "gbx": large_gbx}, headers=HEADERS)
    total_large = r_large.json().get("total", 0)
    print(f"Large box total: {total_large}")
    
    print("Testing small box...")
    r_small = requests.get(BASE_URL, params={**common_params, "gbx": small_gbx}, headers=HEADERS)
    total_small = r_small.json().get("total", 0)
    print(f"Small box total: {total_small}")
    
    if total_small < total_large and total_small > 0:
        print("SUCCESS: gbx parameter effectively filters results on rendered-paginated!")
    else:
        print("FAILED: gbx does not seem to filter or small box is empty.")

test_filtering()
