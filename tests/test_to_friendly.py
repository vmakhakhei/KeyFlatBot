import requests
import json

URL = "https://api.kufar.by/seotools/v1/to-friendly"
HEADERS = {
    "Referer": "https://re.kufar.by/",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}

def test_to_friendly():
    # Example from user prompt
    body = ["ar=240&cat=1010&cur=USD&rgn=7&typ=sell"]
    print(f"Testing to-friendly with body: {body}")
    try:
        r = requests.post(URL, json=body, headers=HEADERS, timeout=15)
        print(f"Status: {r.status_code}")
        if r.status_code == 200:
            print(json.dumps(r.json(), indent=2, ensure_ascii=False))
            # Test with gbx
            body_gbx = ["gbx=b:27.5,53.9,27.6,54.0&cat=1010&cur=USD&typ=sell"]
            r_gbx = requests.post(URL, json=body_gbx, headers=HEADERS, timeout=15)
            print(f"Status GBX: {r_gbx.status_code}")
            if r_gbx.status_code == 200:
                print(json.dumps(r_gbx.json(), indent=2, ensure_ascii=False))
    except Exception as e:
        print(f"Exception: {e}")

test_to_friendly()
