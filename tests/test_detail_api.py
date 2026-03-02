import requests
import json

AD_ID = "1057732852" # A Minsk kvartira
HEADERS = {
    "Referer": "https://re.kufar.by/",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "X-Segmentation": "routing=web_re;platform=web;application=ad_view",
}

# Potential detail APIs
patterns = [
    f"https://api.kufar.by/ad-api/v1/ads/{AD_ID}/rendered",
    f"https://api.kufar.by/ad-api/v1/ads/{AD_ID}",
    f"https://api.kufar.by/search-api/v2/search/rendered-paginated?ad_id={AD_ID}",
]

def test_patterns():
    for p in patterns:
        print(f"Testing pattern: {p}")
        try:
            r = requests.get(p, headers=HEADERS, timeout=10)
            print(f"Status: {r.status_code}")
            if r.status_code == 200:
                print(f"SUCCESS! Found detail API: {p}")
                with open(f"kufar_investigation/details/sample_rendered_{AD_ID}.json", "w") as f:
                    json.dump(r.json(), f, indent=2, ensure_ascii=False)
                # Break if we found a good one
        except Exception as e:
            print(f"Error: {e}")

test_patterns()
