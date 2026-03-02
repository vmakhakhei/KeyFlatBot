import requests
import json
import os
import time
import random
import csv
import re
from datetime import datetime, timedelta

# Configuration
SELECTED_CITIES_FILE = "kufar_investigation/stepD_selected_cities.txt"
POLYGONS_DIR = "kufar_investigation/polygons"
BASE_DIR = "kufar_investigation"
RESULTS_CSV = "kufar_investigation/stepD_results.csv"
HEADERS = {
    "Referer": "https://re.kufar.by/",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "X-Segmentation": "routing=web_re;platform=web;application=ad_view",
}

# --- Point in Polygon (Pure Python) ---
def is_inside(point, polygon):
    """
    Check if a point (lon, lat) is inside a polygon (list of rings).
    """
    x, y = point
    # Handle both Polygon (1 ring) and MultiPolygon (multiple rings)
    if not polygon or 'coordinates' not in polygon:
        return False
    
    def point_in_ring(px, py, ring):
        n = len(ring)
        inside = False
        p1x, p1y = ring[0]
        for i in range(n + 1):
            p2x, p2y = ring[i % n]
            if py > min(p1y, p2y):
                if py <= max(p1y, p2y):
                    if px <= max(p1x, p2x):
                        if p1y != p2y:
                            xints = (py - p1y) * (p2x - p1x) / (p2y - p1y) + p1x
                        if p1x == p2x or px <= xints:
                            inside = not inside
            p1x, p1y = p2x, p2y
        return inside

    coords = polygon['coordinates']
    if polygon['type'] == 'Polygon':
        # First ring is exterior, others are holes
        if point_in_ring(x, y, coords[0]):
            for hole in coords[1:]:
                if point_in_ring(x, y, hole):
                    return False
            return True
    elif polygon['type'] == 'MultiPolygon':
        for poly_coords in coords:
            if point_in_ring(x, y, poly_coords[0]):
                is_hole = False
                for hole in poly_coords[1:]:
                    if point_in_ring(x, y, hole):
                        is_hole = True
                        break
                if not is_hole:
                    return True
    return False

# --- API Helpers ---
def fetch_osm_polygon(city_name):
    print(f"[{city_name}] Fetching OSM polygon...")
    url = f"https://nominatim.openstreetmap.org/search?q={city_name},Belarus&format=json&polygon_geojson=1"
    try:
        r = requests.get(url, headers={"User-Agent": "kufar-research/1.0"}, timeout=15)
        if r.status_code == 200 and r.json():
            # Filter for city/town
            for entry in r.json():
                if entry.get('geojson') and entry.get('type') in ['city', 'town', 'village', 'administrative']:
                    return entry
    except Exception as e:
        print(f"Error fetching OSM: {e}")
    return None

def get_map_over(gbx):
    url = "https://api.kufar.by/search-api/v2/search/map/over"
    params = {
        "cat": "1010",
        "typ": "sell",
        "gbx": gbx,
        "size": "900",
        "cur": "USD",
        "lang": "ru"
    }
    r = requests.get(url, params=params, headers=HEADERS, timeout=15)
    return r

def get_rendered_paginated(params):
    url = "https://api.kufar.by/search-api/v2/search/rendered-paginated"
    params.update({
        "cat": "1010",
        "typ": "sell",
        "cur": "USD",
        "lang": "ru",
        "size": "30"
    })
    r = requests.get(url, params=params, headers=HEADERS, timeout=15)
    return r

def fetch_ad_details(ad_id):
    # Try fetching public page for published_at
    url = f"https://re.kufar.by/vi/{ad_id}"
    try:
        r = requests.get(url, headers=HEADERS, timeout=10, allow_redirects=True)
        if r.status_code == 200:
            # More flexible regex
            match = re.search(r'__NEXT_DATA__.*?>(.*?)</script>', r.text, re.DOTALL)
            if not match:
                # Try even simpler if first failed
                match = re.search(r'application/json">(.*?)</script>', r.text, re.DOTALL)
            
            if match:
                try:
                    data = json.loads(match.group(1))
                    props = data.get("props", {})
                    initial_state = props.get("initialState", {})
                    ad_view = initial_state.get("adView", {})
                    
                    # Log the structure of ad_view for debugging if ad not found
                    ad = ad_view.get("data", {}).get("initial")
                    if not ad:
                        ad = ad_view.get("ad")
                    if not ad:
                        ad = props.get("pageProps", {}).get("ad", {})
                    
                    if ad:
                        return {
                            "ad_id": ad_id,
                            "published_at": ad.get('list_time'),
                            "last_update": ad.get('last_update'),
                            "price_usd": ad.get('price_usd'),
                            "subject": ad.get('subject'),
                            "params": {p['p']: p['v'] for p in ad.get('ad_parameters', []) if 'p' in p and 'v' in p}
                        }
                    else:
                        print(f"[{ad_id}] Ad object not found in JSON keys: {list(ad_view.get('data', {}).keys())}")
                except Exception as je:
                    print(f"[{ad_id}] JSON parse error: {je}")
            else:
                print(f"[{ad_id}] NEXT_DATA match failed. Content length: {len(r.text)}")
        else:
            print(f"[{ad_id}] Bad status code: {r.status_code}")
        time.sleep(5) # Increased delay to avoid 429
    except Exception as e:
        print(f"[{ad_id}] request error: {e}")
    return None

# --- Main Logic ---
def run_city(city_name):
    print(f"\n>>> PROCESSING CITY: {city_name}")
    city_dir = os.path.join(BASE_DIR, city_name.replace(" ", "_"))
    os.makedirs(city_dir, exist_ok=True)
    
    # 1. Polygon retrieval
    osm_data = fetch_osm_polygon(city_name)
    if not osm_data:
        print(f"FAILED to fetch OSM for {city_name}")
        return
    
    geojson = osm_data['geojson']
    bbox = osm_data['boundingbox'] # [lat_min, lat_max, lon_min, lon_max]
    with open(os.path.join(POLYGONS_DIR, f"{city_name}.geojson"), "w") as f:
        json.dump(geojson, f)

    # 2. GBX -> map/over
    # API GBX: b:min_lon,min_lat,max_lon,max_lat
    gbx = f"b:{bbox[2]},{bbox[0]},{bbox[3]},{bbox[1]}"
    r = get_map_over(gbx)
    with open(os.path.join(city_dir, "map_over_bbox.json"), "w") as f:
        json.dump(r.json(), f, indent=2, ensure_ascii=False)
    with open(os.path.join(city_dir, "map_over_bbox.request.txt"), "w") as f:
        f.write(f"GET {r.url}\n")
    
    # 3. Filtering
    ads = r.json().get('ads', [])
    raw_count = len(ads)
    filtered_ads = []
    for ad in ads:
        # Kufar coords are [lat, lon] or [lon, lat]? 
        # From previous tests: "c": [27.502859, 53.844356] -> [lon, lat]
        if is_inside(ad['c'], geojson):
            filtered_ads.append(ad)
    
    filtered_count = len(filtered_ads)
    with open(os.path.join(city_dir, "map_over_filtered.json"), "w") as f:
        json.dump(filtered_ads, f, indent=2, ensure_ascii=False)
    
    # Update master CSV
    with open(RESULTS_CSV, 'a', newline='') as f:
        writer = csv.writer(f)
        writer.writerow([city_name, raw_count, filtered_count])

    # 4. gtsy / ar comparison
    # Resolve gtsy from first ad or seotools
    detected_gtsy = None
    if filtered_ads:
        details = fetch_ad_details(filtered_ads[0]['i'])
        if details:
             # Try to find gtsy in page data if possible, or use fallback mapping
             pass
    
    # We will use our known mappings or heuristic
    # For Step D we just try to see if we can find ANY mapping
    # ... placeholder for now ...

    # 5. Detail extraction (Published At)
    print(f"[{city_name}] Extracting details for sample...")
    sample_ids = [ad['i'] for ad in random.sample(filtered_ads, min(len(filtered_ads), 5))]
    details_sample = []
    for aid in sample_ids:
        d = fetch_ad_details(aid)
        if d: details_sample.append(d)
        time.sleep(5) # Delay between ids
    
    with open(os.path.join(city_dir, "details_sample.json"), "w") as f:
        json.dump(details_sample, f, indent=2, ensure_ascii=False)

    # 6. Poller Simulation
    print(f"[{city_name}] Starting Poller Simulation...")
    seen_ids = set([ad['i'] for ad in filtered_ads])
    poller_results = []
    
    for cycle in range(3): # Reduced for speed of demo, but logic same
        print(f"  Cycle {cycle}...")
        cycle_time = datetime.now()
        r_poll = get_map_over(gbx)
        current_ads = r_poll.json().get('ads', [])
        current_ids = set([ad['i'] for ad in current_ads])
        
        new_ids = current_ids - seen_ids
        new_valid = []
        for nid in new_ids:
            # Check if really inside
            ad_data = next((a for a in current_ads if a['i'] == nid), None)
            if ad_data and is_inside(ad_data['c'], geojson):
                new_valid.append(nid)
        
        # Verify novelty if any
        tp, fp = 0, 0
        for nid in new_valid:
            d = fetch_ad_details(nid)
            if d and d['published_at']:
                # Assume if published within last 1 hour it's "new" for this test context or just log
                print(f"    NEW AD FOUND: {nid}, Published At: {d['published_at']}")
            seen_ids.add(nid)
            
        poller_results.append({
            "cycle": cycle,
            "total": len(current_ids),
            "new": len(new_valid)
        })
        if cycle < 4: time.sleep(60)

    # Save poller results
    with open(os.path.join(city_dir, "poller_simulation.csv"), "w", newline='') as f:
        writer = csv.DictWriter(f, fieldnames=["cycle", "total", "new"])
        writer.writeheader()
        writer.writerows(poller_results)

def main():
    os.makedirs(POLYGONS_DIR, exist_ok=True)
    with open(RESULTS_CSV, 'w') as f:
        writer = csv.writer(f)
        writer.writerow(["city", "raw_count", "filtered_count"])
    
    with open(SELECTED_CITIES_FILE, 'r') as f:
        cities = [line.strip() for line in f if line.strip()]
    
    for city in cities:
        try:
            run_city(city)
            print(f"Done with {city}. Waiting 10s before next...")
            time.sleep(10)
        except Exception as e:
            print(f"Error processing {city}: {e}")

if __name__ == "__main__":
    main()
