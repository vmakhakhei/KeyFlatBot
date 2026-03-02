import requests
import json
import os

HEADERS = {
    "Referer": "https://re.kufar.by/",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "X-Segmentation": "routing=web_re;platform=web;application=ad_view",
}

def get_counts(city, params):
    url = "https://api.kufar.by/search-api/v2/search/rendered-paginated"
    params["cat"] = "1010"
    params["typ"] = "sell"
    params["cur"] = "USD"
    params["size"] = "1" # Just to get total
    try:
        r = requests.get(url, params=params, headers=HEADERS, timeout=10)
        if r.status_code == 200:
            return r.json().get("total", 0)
    except:
        pass
    return -1

def run_compare():
    results = []
    
    # MINSK
    # OSM Minsk BBox: [53.82, 53.96, 27.38, 27.75] (approx from OSM tool)
    # The actual gbx format is b:min_lon,min_lat,max_lon,max_lat
    minsk_gbx = "b:27.38,53.82,27.75,53.96"
    
    cities = [
        {
            "name": "minsk",
            "gbx": minsk_gbx,
            "gtsy": "country-belarus~province-minsk~locality-minsk",
            "rgn": "7",
            "ar": None
        },
        {
            "name": "baranovichi",
            "gbx": "b:25.85,53.05,26.15,53.25",
            "gtsy": "country-belarus~province-brestskaja_oblast~locality-baranovichi",
            "rgn": "1",
            "ar": "37"
        }
    ]
    
    for c in cities:
        print(f"Comparing methods for {c['name']}...")
        row = {"city": c["name"]}
        
        # GBX
        row["gbx_count"] = get_counts(c["name"], {"gbx": c["gbx"]})
        # GTSY
        row["gtsy_count"] = get_counts(c["name"], {"gtsy": c["gtsy"]})
        # AR/RGN
        p_ar = {"rgn": c["rgn"]}
        if c["ar"]: p_ar["ar"] = c["ar"]
        row["ar_rgn_count"] = get_counts(c["name"], p_ar)
        
        results.append(row)
        print(row)

    with open("kufar_investigation/analysis/method_comparison.json", "w") as f:
        json.dump(results, f, indent=2)

run_compare()
