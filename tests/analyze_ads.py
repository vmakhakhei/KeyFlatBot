import requests
import re
import json
import os

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://re.kufar.by/"
}

def analyze_ad(ad_id, city):
    url = f"https://re.kufar.by/vi/minsk/kupit/kvartiru/{ad_id}"
    print(f"Analyzing ad {ad_id} in {city}...")
    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
        r.raise_for_status()
        html = r.text
        
        # Save HTML snippet
        os.makedirs(f"kufar_investigation/{city}", exist_ok=True)
        with open(f"kufar_investigation/{city}/ad_{ad_id}.html", "w") as f:
            f.write(html[:5000]) # First 5k chars for investigation
            
        # Search for coordinates
        # Look for "coordinates" or "lat"/"phi" etc in window.__INIT_STATE__ or similar
        found = False
        patterns = [
            r'"coordinates"\s*:\s*\[([-.\d]+),\s*([-.\d]+)\]',
            r'"lat"\s*:\s*([-.\d]+)',
            r'"lon"\s*:\s*([-.\d]+)',
            r'"phi"\s*:\s*([-.\d]+)',
            r'"lam"\s*:\s*([-.\d]+)',
        ]
        
        results = {}
        for p in patterns:
            matches = re.findall(p, html)
            if matches:
                results[p] = matches
                found = True
        
        if found:
            print(f"Found something for {ad_id}: {results}")
            with open(f"kufar_investigation/{city}/ad_{ad_id}_extract.json", "w") as f:
                json.dump(results, f, indent=2)
        else:
            print(f"No coordinates found in HTML for {ad_id}")
            
    except Exception as e:
        print(f"Error analyzing ad {ad_id}: {e}")

# Ad IDs from Minsk map search
minsk_ads = [1057732852, 1056547197]
for aid in minsk_ads:
    analyze_ad(aid, "minsk")
