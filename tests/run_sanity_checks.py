import requests
import json
import os

HEADERS = {
    "Referer": "https://re.kufar.by/",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "X-Segmentation": "routing=web_re;platform=web;application=ad_view",
}

def save_test(name, url, params, city):
    print(f"Testing {name} for {city}...")
    try:
        r = requests.get(url, params=params, headers=HEADERS, timeout=15)
        print(f"Status: {r.status_code}")
        os.makedirs(f"kufar_investigation/{city}", exist_ok=True)
        with open(f"kufar_investigation/{city}/{name}.request.txt", "w") as f:
            f.write(f"URL: {r.url}\nMethod: GET\nHeaders: {json.dumps(HEADERS, indent=2)}\n")
        if r.status_code == 200:
            with open(f"kufar_investigation/{city}/{name}.response.json", "w") as f:
                json.dump(r.json(), f, indent=2, ensure_ascii=False)
        else:
            with open(f"kufar_investigation/{city}/{name}.error.txt", "w") as f:
                f.write(r.text)
    except Exception as e:
        print(f"Error: {e}")

# MINSK SANITY
minsk_gbx = "b:27.406533179913474,53.99007783673278,27.802040992413467,54.13750727219971"
save_test("map_over_bbox_small", "https://api.kufar.by/search-api/v2/search/map/over", 
          {"cat": "1010", "typ": "sell", "cur": "USD", "gbx": minsk_gbx, "size": "30"}, "minsk")

save_test("rendered_paged_bbox", "https://api.kufar.by/search-api/v2/search/rendered-paginated", 
          {"cat": "1010", "typ": "sell", "cur": "USD", "gbx": minsk_gbx, "size": "30"}, "minsk")

# BARANOVICHI SANITY
bar_gbx = "b:25.9,53.05,26.15,53.2"
save_test("map_over_bbox", "https://api.kufar.by/search-api/v2/search/map/over", 
          {"cat": "1010", "typ": "sell", "cur": "USD", "gbx": bar_gbx, "size": "30"}, "baranovichi")

save_test("rendered_paged_gtsy", "https://api.kufar.by/search-api/v2/search/rendered-paginated", 
          {"cat": "1010", "typ": "sell", "cur": "USD", "gtsy": "country-belarus~province-brestskaja_oblast~locality-baranovichi", "size": "30"}, "baranovichi")

save_test("rendered_paged_ar", "https://api.kufar.by/search-api/v2/search/rendered-paginated", 
          {"cat": "1010", "typ": "sell", "cur": "USD", "ar": "37", "rgn": "1", "size": "30"}, "baranovichi")
