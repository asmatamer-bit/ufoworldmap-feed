import json
import os
import re
import time
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

ARCHIVE_FILE = "sightings.json"
CUSTOM_FILE = "custom_reports.json"
CACHE_FILE = "geocode_cache.json"
UAP_AMERICA_URL = "https://uapamericatv.com/data/downloads/sightings.json"
NUFORC_RSS_URL = "https://nuforc.org/feed/"
REDDIT_UFOS_URL = "https://www.reddit.com/r/UFOs/new.json?limit=40"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; UFOWorldMapBot/2.0; +https://ufoworldmap.com)"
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
            coords = [round(float(res[0]["lat"]), 4), round(float(res[0]["lon"]), 4)]
            cache[key] = coords
            time.sleep(1.1)
            return coords
    except Exception:
        pass
    cache[key] = None
    return None

def pull_nuforc_rss(cache):
    items = []
    try:
        xml_raw = fetch_url(NUFORC_RSS_URL, timeout=20)
        root = ET.fromstring(xml_raw)
        for item in root.findall(".//item")[:25]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or NUFORC_RSS_URL).strip()
            desc = re.sub(r"<[^>]+>", "", item.findtext("description") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            if not title:
                continue
            coords = geocode_place(title, cache)
            if not coords:
                continue
            dt_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            try:
                from email.utils import parsedate_to_datetime
                dt_str = parsedate_to_datetime(pub).strftime("%Y-%m-%d")
            except Exception:
                pass
            uid = f"nuforc-rss-{abs(hash(link + title))}"
            items.append({
                "id": uid,
                "date": dt_str,
                "place": title,
                "country": title.split(",")[-1].strip() if "," in title else "Global",
                "region": title,
                "lat": coords[0],
                "lon": coords[1],
                "category": "UAP",
                "status": "reported",
                "status_label": "NUFORC Feed",
                "summary": desc[:260] if desc else f"Sighting report logged: {title}",
                "source_name": "NUFORC",
                "source_url": link
            })
    except Exception as e:
        print(f"NUFORC RSS skipped: {e}")
    return items

def pull_reddit_sightings(cache):
    items = []
    try:
        raw = fetch_url(REDDIT_UFOS_URL, timeout=20)
        data = json.loads(raw)
        for child in data.get("data", {}).get("children", []):
            post = child.get("data", {})
            flair = (post.get("link_flair_text") or "").lower()
            title = (post.get("title") or "").strip()
            if "sighting" not in flair and not re.search(r"\b(sighting|spotted|observed|over\s+[A-Z][a-z]+)\b", title):
                continue
            loc_m = re.search(r"\b(?:in|over|near)\s+([A-Z][a-zA-Z\s]{2,25}(?:,\s*[A-Z]{2,})?)", title)
            if not loc_m:
                continue
            place = loc_m.group(1).strip(" .,-")
            coords = geocode_place(place, cache)
            if not coords:
                continue
            created = post.get("created_utc", time.time())
            dt_str = datetime.fromtimestamp(created, tz=timezone.utc).strftime("%Y-%m-%d")
            uid = f"reddit-{post.get('id', abs(hash(title)))}"
            items.append({
                "id": uid,
                "date": dt_str,
                "place": place,
                "country": place.split(",")[-1].strip() if "," in place else "Global",
                "region": place,
                "lat": coords[0],
                "lon": coords[1],
                "category": "UAP / Sighting",
                "status": "reported",
                "status_label": "Community Witness Log",
                "summary": title[:260],
                "source_name": "r/UFOs Sighting Log",
                "source_url": "https://www.reddit.com" + post.get("permalink", "")
            })
    except Exception as e:
        print(f"Reddit sightings skipped: {e}")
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
    for item in pull_nuforc_rss(cache):
        merged[str(item["id"])] = item
    for item in pull_reddit_sightings(cache):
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
