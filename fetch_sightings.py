import json
import os
import re
import urllib.request
from datetime import datetime, timezone

ARCHIVE_FILE = "sightings.json"
CUSTOM_FILE = "custom_reports.json"
UAP_AMERICA_URL = "https://uapamericatv.com/data/downloads/sightings.json"
GDELT_GEO_URL = "https://api.gdeltproject.org/api/v2/geo/geo?query=(UFO%20OR%20UAP%20OR%20%22unidentified%20flying%20object%22%20OR%20%22mysterious%20lights%22)&mode=PointData&format=GeoJSON&timespan=7d&maxpoints=60"

HEADERS = {
    "User-Agent": "UFOWorldMapBot/3.1 (+https://ufoworldmap.com)"
}

def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default

def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def fetch_url(url, timeout=25):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")

def format_display_date(dt_str):
    try:
        dt = datetime.strptime(dt_str[:10], "%Y-%m-%d")
        return dt.strftime("%b %-d, %Y") if os.name != "nt" else dt.strftime("%b %d, %Y").replace(" 0", " ")
    except Exception:
        return dt_str

def detect_category(text):
    t = text.lower()
    if any(w in t for w in ["triangle", "triangular", "chevron", "v-shape"]):
        return "Triangle"
    if any(w in t for w in ["disc", "disk", "saucer"]):
        return "Disc"
    if any(w in t for w in ["cigar", "cylinder", "tube"]):
        return "Cylinder"
    if any(w in t for w in ["orb", "sphere", "ball"]):
        return "Sphere / Orb"
    if any(w in t for w in ["light", "flash", "fireball", "glow"]):
        return "Light / Orb"
    return "UAP / Sighting"

def normalize_item(item):
    dt_str = str(item.get("date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"))[:10]
    uid = str(item.get("id") or f"item-{abs(hash(str(item)))}")
    item["date"] = dt_str
    item["date_precision"] = item.get("date_precision") or "day"
    item["date_display"] = item.get("date_display") or format_display_date(dt_str)
    item["sort_key"] = f"{dt_str}|day|{uid}"
    return item

def pull_gdelt_sightings():
    items = []
    try:
        raw = fetch_url(GDELT_GEO_URL, timeout=25)
        data = json.loads(raw)
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        for feat in data.get("features", []):
            geom = feat.get("geometry") or {}
            coords = geom.get("coordinates") or []
            props = feat.get("properties") or {}
            if len(coords) < 2:
                continue

            lon = round(float(coords[0]), 4)
            lat = round(float(coords[1]), 4)
            if lat == 0.0 and lon == 0.0:
                continue

            place_name = (props.get("name") or "Global Observation Zone").strip()
            html_blob = props.get("html") or ""

            m_link = re.search(r'href="([^"]+)"[^>]*>([^<]+)<', html_blob)
            if m_link:
                src_url = m_link.group(1).strip()
                headline = re.sub(r"\s+", " ", m_link.group(2)).strip()
            else:
                src_url = "https://www.gdeltproject.org/"
                headline = f"Global UAP / aerial anomaly report near {place_name}."

            country = place_name.split(",")[-1].strip() if "," in place_name else place_name
            uid = f"gdelt-{abs(hash(place_name + str(lat) + str(lon)))}"

            items.append(normalize_item({
                "id": uid,
                "date": today_str,
                "place": place_name,
                "country": country,
                "region": place_name,
                "lat": lat,
                "lon": lon,
                "category": detect_category(headline),
                "status": "reported",
                "status_label": "Reported / Unverified",
                "summary": headline[:260],
                "source_name": "GDELT Global Radar",
                "source_url": src_url
            }))
    except Exception as e:
        print(f"GDELT fetch error: {e}")
    return items

def main():
    existing_archive = load_json(ARCHIVE_FILE, {"items": []})
    merged = {}

    for item in existing_archive.get("items", []):
        if item.get("id"):
            merged[str(item["id"])] = normalize_item(item)

    try:
        raw_uap = fetch_url(UAP_AMERICA_URL, timeout=25)
        uap_data = json.loads(raw_uap)
        for item in uap_data.get("items", []):
            if item.get("id"):
                merged[str(item["id"])] = normalize_item(item)
    except Exception as e:
        print(f"UAP America fetch skipped: {e}")

    for item in pull_gdelt_sightings():
        merged[str(item["id"])] = item

    custom_items = load_json(CUSTOM_FILE, [])
    if isinstance(custom_items, list):
        for item in custom_items:
            if item.get("id"):
                merged[str(item["id"])] = normalize_item(item)

    all_items = sorted(merged.values(), key=lambda x: str(x.get("sort_key", "")), reverse=True)
    countries = sorted({i.get("country") for i in all_items if i.get("country")})

    output = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "count": len(all_items),
        "countries": len(countries),
        "items": all_items
    }
    save_json(ARCHIVE_FILE, output)
    print(f"Saved {len(all_items)} total archived sightings.")

if __name__ == "__main__":
    main()
