import requests
import json

# Fetching OSM BBox/Polygon for Minsk via Nominatim (Simple BBox for now)
def get_osm_data(city_name):
    print(f"Fetching OSM data for {city_name}...")
    url = f"https://nominatim.openstreetmap.org/search?city={city_name}&format=json&polygon_geojson=1"
    headers = {"User-Agent": "kufar-investigation-bot/1.0"}
    try:
        r = requests.get(url, headers=headers)
        if r.status_code == 200 and r.json():
            data = r.json()[0]
            with open(f"kufar_investigation/polygons/{city_name}.geojson", "w") as f:
                json.dump(data.get("geojson", {}), f, indent=2)
            print(f"Saved polygon for {city_name}")
            return data.get("boundingbox") # [lat_min, lat_max, lon_min, lon_max]
    except Exception as e:
        print(f"Error fetching OSM data: {e}")
    return None

get_osm_data("Minsk")
get_osm_data("Baranovichi")
