import json
import os
import re
import time
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

ARCHIVE_FILE = "sightings.json"
CUSTOM_FILE = "custom_reports.json"
CACHE_FILE = "geocode_cache.json"
UAP_AMERICA_URL = "https://uapamericatv.com/data/downloads/sightings.json"

RSS_FEEDS = [
    ("https://www.reddit.com/r/UFOs/new/.rss?limit=40", "r/UFOs Sighting Log"),
    ("https://www.reddit.com/r/UAP/new/.rss?limit=25", "r/UAP Sighting Log"),
    ("https://news.google.com/rss/search?q=UFO+OR+UAP+sighting+spotted+sky&hl=en-US&gl=US&ceid=US:en", "Global UAP News Wire")
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"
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

def geocode_place(place_query, cache):
    key = place_query.strip().lower()
    if key in cache:
        return cache[key]
    try:
        q = urllib.parse.quote(place_query)
        url = f"https://nominatim.openstreetmap.org/search?q={q}&format=json&limit=1"
        raw = fetch_url(url, timeout=10)
        res = json.loads(raw)
        if res:
            display = res[0].get("display_name", place_query)
            country = display.split(",")[-1].strip() if "," in display else place_query
            info = {
                "lat": round(float(res[0]["lat"]), 4),
                "lon": round(float(res[0]["lon"]), 4),
                "country": country
            }
            cache[key] = info
            time.sleep(1.1)
            return info
    except Exception:
        pass
    cache[key] = None
    return None

def extract_location(text):
    patterns = [
        r"\b(?:in|over|near|above|from)\s+([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+){0,2}(?:,\s*[A-Z]{2,}[a-zA-Z\s]*)?)",
        r"\[([A-Z][a-zA-Z\s,]{2,30})\]",
        r"\(([A-Z][a-zA-Z\s,]{2,30})\)"
    ]
    blacklist = {"The", "This", "That", "There", "Here", "What", "When", "Why", "How", "Video", "Photo", "Update", "Sighting", "UFO", "UAP", "Night", "Sky", "Clouds"}
    for pat in patterns:
        for m in re.finditer(pat, text):
            candidate = m.group(1).strip(" .,-:;")
            first_word = candidate.split()[0] if candidate else ""
            if len(candidate) >= 3 and first_word not in blacklist:
                return candidate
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

def parse_rss_feed(feed_url, source_label, cache, max_items=15):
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

            # Sadece gozlem/ihbar icerikli basliklari filtrele
            if not re.search(r"\b(sighting|spotted|observed|saw|witness|hovering|over|sky|orb|lights|craft|object|ufo|uap)\b", title, re.I):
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

            place = extract_location(title)
            if not place:
                continue

            geo = geocode_place(place, cache)
            if not geo:
                continue

            clean_title = re.sub(r"\s+-\s+[^-]+$", "", title).strip()
            uid = f"rss-{abs(hash(link or clean_title))}"
            items.append({
                "id": uid,
                "date": dt_str,
                "place": place,
                "country": geo["country"],
                "region": place,
                "lat": geo["lat"],
                "lon": geo["lon"],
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

    cache = load_json(CACHE_FILE, {})
    for feed_url, label in RSS_FEEDS:
        for item in parse_rss_feed(feed_url, label, cache, max_items=15):
            merged[str(item["id"])] = item
    save_json(CACHE_FILE, cache)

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
