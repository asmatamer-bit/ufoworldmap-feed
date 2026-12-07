import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

ARCHIVE_FILE = "sightings.json"
CUSTOM_FILE = "custom_reports.json"
UAP_AMERICA_URL = "https://uapamericatv.com/data/downloads/sightings.json"

RSS_FEEDS = [
    ("https://news.google.com/rss/search?q=UFO+OR+UAP+sighting+spotted+sky&hl=en-US&gl=US&ceid=US:en", "Global UAP News Wire"),
    ("https://news.google.com/rss/search?q=mysterious+lights+OR+unidentified+object+spotted+sky&hl=en-US&gl=US&ceid=US:en", "Global Sky Watch"),
    ("https://www.reddit.com/r/UFOs/new/.rss?limit=50", "r/UFOs Sighting Log"),
    ("https://www.reddit.com/r/UAP/new/.rss?limit=30", "r/UAP Sighting Log")
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"
}

# Dış API engeline takılmayan yerleşik küresel koordinat sözlüğü
LOCATIONS = {
    "istanbul": ("Istanbul, Turkey", "Turkey", 41.0082, 28.9784),
    "ankara": ("Ankara, Turkey", "Turkey", 39.9334, 32.8597),
    "izmir": ("Izmir, Turkey", "Turkey", 38.4237, 27.1428),
    "turkey": ("Turkey", "Turkey", 38.9637, 35.2433),
    "new york": ("New York, USA", "United States", 40.7128, -74.0060),
    "los angeles": ("Los Angeles, CA, USA", "United States", 34.0522, -118.2437),
    "chicago": ("Chicago, IL, USA", "United States", 41.8781, -87.6298),
    "houston": ("Houston, TX, USA", "United States", 29.7604, -95.3698),
    "phoenix": ("Phoenix, AZ, USA", "United States", 33.4484, -112.0740),
    "las vegas": ("Las Vegas, NV, USA", "United States", 36.1699, -115.1398),
    "miami": ("Miami, FL, USA", "United States", 25.7617, -80.1918),
    "seattle": ("Seattle, WA, USA", "United States", 47.6062, -122.3321),
    "denver": ("Denver, CO, USA", "United States", 39.7392, -104.9903),
    "san diego": ("San Diego, CA, USA", "United States", 32.7157, -117.1611),
    "austin": ("Austin, TX, USA", "United States", 30.2672, -97.7431),
    "dallas": ("Dallas, TX, USA", "United States", 32.7767, -96.7970),
    "boston": ("Boston, MA, USA", "United States", 42.3601, -71.0589),
    "california": ("California, USA", "United States", 36.7783, -119.4179),
    "texas": ("Texas, USA", "United States", 31.9686, -99.9018),
    "florida": ("Florida, USA", "United States", 27.6648, -81.5158),
    "arizona": ("Arizona, USA", "United States", 34.0489, -111.0937),
    "nevada": ("Nevada, USA", "United States", 38.8026, -116.4194),
    "new jersey": ("New Jersey, USA", "United States", 40.0583, -74.4057),
    "ohio": ("Ohio, USA", "United States", 40.4173, -82.9071),
    "washington": ("Washington, USA", "United States", 47.7511, -120.7401),
    "colorado": ("Colorado, USA", "United States", 39.5501, -105.7821),
    "michigan": ("Michigan, USA", "United States", 44.3148, -85.6024),
    "oregon": ("Oregon, USA", "United States", 43.8041, -120.5542),
    "pennsylvania": ("Pennsylvania, USA", "United States", 41.2033, -77.1945),
    "utah": ("Utah, USA", "United States", 39.3210, -111.0937),
    "alaska": ("Alaska, USA", "United States", 64.2008, -149.4937),
    "hawaii": ("Hawaii, USA", "United States", 19.8968, -155.5828),
    "london": ("London, UK", "United Kingdom", 51.5072, -0.1276),
    "manchester": ("Manchester, UK", "United Kingdom", 53.4808, -2.2426),
    "scotland": ("Scotland, UK", "United Kingdom", 56.4907, -4.2026),
    "uk": ("United Kingdom", "United Kingdom", 55.3781, -3.4360),
    "united kingdom": ("United Kingdom", "United Kingdom", 55.3781, -3.4360),
    "toronto": ("Toronto, Canada", "Canada", 43.6532, -79.3832),
    "vancouver": ("Vancouver, Canada", "Canada", 49.2827, -123.1207),
    "montreal": ("Montreal, Canada", "Canada", 45.5017, -73.5673),
    "canada": ("Canada", "Canada", 56.1304, -106.3468),
    "sydney": ("Sydney, Australia", "Australia", -33.8688, 151.2093),
    "melbourne": ("Melbourne, Australia", "Australia", -37.8136, 144.9631),
    "perth": ("Perth, Australia", "Australia", -31.9505, 115.8605),
    "australia": ("Australia", "Australia", -25.2744, 133.7751),
    "paris": ("Paris, France", "France", 48.8566, 2.3522),
    "france": ("France", "France", 46.2276, 2.2137),
    "berlin": ("Berlin, Germany", "Germany", 52.5200, 13.4050),
    "germany": ("Germany", "Germany", 51.1657, 10.4515),
    "rome": ("Rome, Italy", "Italy", 41.9028, 12.4964),
    "italy": ("Italy", "Italy", 41.8719, 12.5674),
    "madrid": ("Madrid, Spain", "Spain", 40.4168, -3.7038),
    "spain": ("Spain", "Spain", 40.4637, -3.7492),
    "amsterdam": ("Amsterdam, Netherlands", "Netherlands", 52.3676, 4.9041),
    "netherlands": ("Netherlands", "Netherlands", 52.1326, 5.2913),
    "tokyo": ("Tokyo, Japan", "Japan", 35.6762, 139.6503),
    "japan": ("Japan", "Japan", 36.2048, 138.2529),
    "seoul": ("Seoul, South Korea", "South Korea", 37.5665, 126.9780),
    "mexico city": ("Mexico City, Mexico", "Mexico", 19.4326, -99.1332),
    "mexico": ("Mexico", "Mexico", 23.6345, -102.5528),
    "brazil": ("Brazil", "Brazil", -14.2350, -51.9253),
    "sao paulo": ("São Paulo, Brazil", "Brazil", -23.5505, -46.6333),
    "argentina": ("Argentina", "Argentina", -38.4161, -63.6167),
    "chile": ("Chile", "Chile", -35.6751, -71.5430),
    "peru": ("Peru", "Peru", -9.1900, -75.0152),
    "india": ("India", "India", 20.5937, 78.9629),
    "china": ("China", "China", 35.8617, 104.1954),
    "russia": ("Russia", "Russia", 61.5240, 105.3188),
    "moscow": ("Moscow, Russia", "Russia", 55.7558, 37.6173),
    "ukraine": ("Ukraine", "Ukraine", 48.3794, 31.1656),
    "poland": ("Poland", "Poland", 51.9194, 19.1451),
    "sweden": ("Sweden", "Sweden", 60.1282, 18.6435),
    "norway": ("Norway", "Norway", 60.4720, 8.4689),
    "ireland": ("Ireland", "Ireland", 53.1424, -7.6921),
    "new zealand": ("New Zealand", "New Zealand", -40.9006, 174.8860),
    "south africa": ("South Africa", "South Africa", -30.5595, 22.9375)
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

def fetch_url(url, timeout=20):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")

def match_location(text):
    t = " " + re.sub(r"[^a-zA-Z\s]", " ", text.lower()) + " "
    for key in sorted(LOCATIONS.keys(), key=len, reverse=True):
        if f" {key} " in t:
            return LOCATIONS[key]
    return None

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

def parse_rss_feed(feed_url, source_label, max_items=20):
    items = []
    try:
        xml_raw = fetch_url(feed_url, timeout=20)
        root = ET.fromstring(xml_raw)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        entries = root.findall(".//item") or root.findall(".//atom:entry", ns)

        count = 0
        for entry in entries:
            title_el = entry.find("title") if entry.find("title") is not None else entry.find("atom:title", ns)
            title = (title_el.text or "").strip() if title_el is not None else ""
            if not title:
                continue

            if not re.search(r"\b(sighting|spotted|observed|saw|witness|hovering|over|sky|orb|lights|craft|object|ufo|uap|drone)\b", title, re.I):
                continue

            loc = match_location(title)
            if not loc:
                continue

            link_el = entry.find("link") if entry.find("link") is not None else entry.find("atom:link", ns)
            link = ""
            if link_el is not None:
                link = link_el.attrib.get("href") or (link_el.text or "").strip()

            date_el = (
                entry.find("pubDate")
                if entry.find("pubDate") is not None
                else (entry.find("atom:updated", ns) if entry.find("atom:updated", ns) is not None else entry.find("atom:published", ns))
            )
            dt_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            if date_el is not None and date_el.text:
                try:
                    dt_str = parsedate_to_datetime(date_el.text.strip()).strftime("%Y-%m-%d")
                except Exception:
                    m_dt = re.search(r"(\d{4}-\d{2}-\d{2})", date_el.text)
                    if m_dt:
                        dt_str = m_dt.group(1)

            place, country, lat, lon = loc
            clean_title = re.sub(r"\s+-\s+[^-]+$", "", title).strip()
            uid = f"rss-{abs(hash(link or clean_title))}"
            items.append({
                "id": uid,
                "date": dt_str,
                "place": place,
                "country": country,
                "region": country,
                "lat": lat,
                "lon": lon,
                "category": detect_category(clean_title),
                "status": "reported",
                "status_label": source_label,
                "summary": clean_title[:260],
                "source_name": source_label,
                "source_url": link or feed_url
            })
            count += 1
            if count >= max_items:
                break
    except Exception as e:
        print(f"Feed skipped ({source_label}): {e}")
    return items

def main():
    existing_archive = load_json(ARCHIVE_FILE, {"items": []})
    merged = {}

    for item in existing_archive.get("items", []):
        if item.get("id"):
            merged[str(item["id"])] = item

    try:
        raw_uap = fetch_url(UAP_AMERICA_URL, timeout=25)
        uap_data = json.loads(raw_uap)
        for item in uap_data.get("items", []):
            if item.get("id"):
                merged[str(item["id"])] = item
    except Exception as e:
        print(f"UAP America fetch skipped: {e}")

    for feed_url, label in RSS_FEEDS:
        for item in parse_rss_feed(feed_url, label, max_items=20):
            merged[str(item["id"])] = item

    custom_items = load_json(CUSTOM_FILE, [])
    if isinstance(custom_items, list):
        for item in custom_items:
            if item.get("id"):
                merged[str(item["id"])] = item

    all_items = sorted(merged.values(), key=lambda x: str(x.get("date", "")), reverse=True)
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
