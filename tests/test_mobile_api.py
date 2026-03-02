import requests
import json

BASE_URL = "https://api.kufar.by/search-api/v2/search/rendered-paginated"
MOBILE_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1"
HEADERS = {
    "Referer": "https://re.kufar.by/",
    "User-Agent": MOBILE_UA,
    "X-Segmentation": "routing=web_re;platform=mobile_web;application=ad_view", # Adjusted platform
}

def test_mobile():
    params = {"cat": "1010", "typ": "sell", "cur": "USD", "lang": "ru", "size": "5", "gtsy": "country-belarus~province-minsk~locality-minsk"}
    print(f"Testing with Mobile UA and X-Segmentation mobile_web...")
    r = requests.get(BASE_URL, params=params, headers=HEADERS)
    print(f"Status: {r.status_code}")
    if r.status_code == 200:
        data = r.json()
        ads = data.get("ads", [])
        if ads:
            first_ad = ads[0]
            # Check for coordinates
            has_coords = "coordinates" in first_ad or "lat" in first_ad or "c" in first_ad
            print(f"Mobile response has coords: {has_coords}")
            # print(json.dumps(first_ad, indent=2, ensure_ascii=False)[:500])
    else:
        print(f"Failure: {r.text[:200]}")

test_mobile()
