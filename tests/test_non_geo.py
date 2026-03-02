import requests
import json
import os

HEADERS = {
    "Referer": "https://re.kufar.by/",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "X-Segmentation": "routing=web_re;platform=web;application=ad_view",
}

def test_config(name, params, city):
    url = "https://api.kufar.by/search-api/v2/search/rendered-paginated"
    print(f"Testing {name} for {city}...")
    try:
        r = requests.get(url, params=params, headers=HEADERS, timeout=15)
        print(f"Status: {r.status_code}")
        os.makedirs(f"kufar_investigation/{city}/non_geo", exist_ok=True)
        with open(f"kufar_investigation/{city}/non_geo/{name}.response.json", "w") as f:
            if r.status_code == 200:
                json.dump(r.json(), f, indent=2, ensure_ascii=False)
            else:
                f.write(r.text)
    except Exception as e:
        print(f"Error: {e}")

# MINSK TESTS
# 1. rgn only (7)
test_config("rgn_only", {"cat": "1010", "typ": "sell", "rgn": "7", "size": "10"}, "minsk")
# 2. ar only (240 - Minsk region)
test_config("ar_only", {"cat": "1010", "typ": "sell", "ar": "240", "size": "10"}, "minsk")
# 3. gtsy only
test_config("gtsy_only", {"cat": "1010", "typ": "sell", "gtsy": "country-belarus~province-minsk~locality-minsk", "size": "10"}, "minsk")

# BARANOVICHI TESTS
# 1. ar+rgn (37, 1)
test_config("ar_rgn_combo", {"cat": "1010", "typ": "sell", "ar": "37", "rgn": "1", "size": "10"}, "baranovichi")

# SITEMAP CHECK
def check_sitemap():
    url = "https://www.kufar.by/sitemap.xml"
    print("Checking sitemap.xml...")
    r = requests.get(url, headers=HEADERS)
    print(f"Sitemap Status: {r.status_code}")
    with open("kufar_investigation/sitemap_status.txt", "w") as f:
        f.write(f"Status: {r.status_code}\nSnippet:\n{r.text[:2000]}")

check_sitemap()
