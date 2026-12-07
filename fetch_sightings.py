import json
import os
import re
import time
import urllib.request
import urllib.parse
from datetime import datetime, timezone

ARCHIVE_FILE = "sightings.json"
CUSTOM_FILE = "custom_reports.json"
CACHE_FILE = "geocode_cache.json"
UAP_AMERICA_URL = "https://uapamericatv.com/data/downloads/sightings.json"
NUFORC_URL = "https://nuforc.org/subndx/?id=all"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) UFOWorldMapBot/1.0"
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

def parse_nuforc_date(raw_date):
    m = re.search(r"(\d{4}-\d{2}-\d{2})", raw_date)
    if m:
        return m.group(1)
    m2 = re.search(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", raw_date)
    if m2:
        mo, da, yr = m2.groups()
        yr = f"20{yr}" if len(yr) == 2 else yr
        return f"{yr}-{int(mo):02d}-{int(da):02d}"
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")

def pull_nuforc(cache, limit=30):
    items = []
    try:
        html = fetch_url(NUFORC_URL, timeout=25)
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.S | re.I)
        count = 0
        for row in rows:
            cols = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.S | re.I)]
            if len(cols) < 6:
                continue
            link_m = re.search(r'href=["\']([^"\']*sighting/\?id=\d+[^"\']*)["\']', row, flags=re.I)
            source_url = link_m.group(1) if link_m else NUFORC_URL
            if source_url.startswith("/"):
                source_url = "https://nuforc.org" + source_url

            raw_dt, city, state, country, shape, summary = cols[0], cols[1], cols[2], cols[3], cols[4], cols[5]
            if not city and not country:
                continue

            country = country or "USA"
            place_parts = [p for p in [city, state, country] if p]
            place = ", ".join(place_parts)
            coords = geocode_place(place, cache)
            if not coords:
                continue

            date_str = parse_nuforc_date(raw_dt)
            uid_m = re.search(r"id=(\d+)", source_url)
            uid = f"nuforc-{uid_m.group(1)}" if uid_m else f"nuforc-{abs(hash(place + date_str + summary[:25]))}"

            items.append({
                "id": uid,
                "date": date_str,
                "place": place,
                "country": country,
                "region": state or country,
                "lat": coords[0],
                "lon": coords[1],
                "category": shape or "UAP",
                "status": "reported",
                "status_label": "NUFORC Public Log",
                "summary": summary[:280] if summary else "Witness sighting logged via NUFORC.",
                "source_name": "NUFORC",
                "source_url": source_url
            })
            count += 1
            if count >= limit:
                break
    except Exception as e:
        print(f"NUFORC fetch skipped: {e}")
    return items

def main():
    existing_archive = load_json(ARCHIVE_FILE, {"items": []})
    merged = {}

    # 1. Mevcut kalici arsivdeki tum kayitlari koru
    for item in existing_archive.get("items", []):
        if item.get("id"):
            merged[str(item["id"])] = item

    # 2. UAP America akisini cek ve arsivle
    try:
        raw_uap = fetch_url(UAP_AMERICA_URL, timeout=25)
        uap_data = json.loads(raw_uap)
        for item in uap_data.get("items", []):
            if item.get("id"):
                merged[str(item["id"])] = item
    except Exception as e:
        print(f"UAP America fetch skipped (archive preserved): {e}")

    # 3. NUFORC son ihbarlarini cek ve arsivle
    cache = load_json(CACHE_FILE, {})
    nuforc_items = pull_nuforc(cache, limit=30)
    for item in nuforc_items:
        merged[str(item["id"])] = item
    save_json(CACHE_FILE, cache)

    # 4. Senin ozel onayli ihbarlarini en uste ekle
    custom_items = load_json(CUSTOM_FILE, [])
    if isinstance(custom_items, list):
        for item in custom_items:
            if item.get("id"):
                merged[str(item["id"])] = item

    # Tarihe gore yeniden eskiye sirala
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
