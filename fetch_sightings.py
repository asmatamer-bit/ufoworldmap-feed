import csv
import hashlib
import io
import json
import math
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlparse


ARCHIVE_FILE = "sightings.json"
CUSTOM_FILE = "custom_reports.json"
GDELT_NEWS_FILE = "gdelt_news.json"
IGNORED_FILE = "ignored_ids.json"

LAYERS_DIR = "layers"
INITIAL_LIMIT = 500

ERA_FILES = {
    "era_pre_1990": os.path.join(LAYERS_DIR, "era_pre_1990.json"),
    "era_1990_2019": os.path.join(LAYERS_DIR, "era_1990_2019.json"),
    "era_2020_2025": os.path.join(LAYERS_DIR, "era_2020_2025.json"),
    "era_2026": os.path.join(LAYERS_DIR, "era_2026.json"),
}

UAP_AMERICA_URL = (
    "https://uapamericatv.com/data/downloads/sightings.json"
)

# İsteğe bağlı tarihsel kaynaklar (GitHub Actions env: UWM_HISTORICAL_URLS="url1,url2")
DEFAULT_HISTORICAL_URLS = []

GDELT_DOC_URL = (
    "https://api.gdeltproject.org/api/v2/doc/doc"
)

GDELT_QUERY = (
    '(UFO OR UAP OR "unidentified flying object" '
    'OR "unidentified aerial phenomenon" '
    'OR "flying saucer" OR "mysterious lights")'
)

HEADERS = {
    "User-Agent": "UFOWorldMapBot/4.3 (+https://ufoworldmap.com)"
}

GENERIC_URLS = {
    "https://www.ufo-db.com/WfrmSichtungListe.aspx",
    "https://www.ufomeldpunt.nl/",
    "https://droneobservatory.eu/en/incidents",
    "https://droneobservatory.eu/en/incidents/2026",
    "https://www.war.gov/UFO/",
    "https://ufoworldmap.com/report/",
}

DEDUPE_STOPWORDS = {
    "the", "and", "for", "that", "with", "from", "over", "near", "after",
    "before", "seen", "spotted", "reported", "object", "objects", "ufo",
    "uap", "light", "lights", "sky", "mystery", "strange", "unknown", "into",
    "witness", "local", "time", "official", "explanation", "found"
}


def utc_now():
    return datetime.now(timezone.utc)


def today_string():
    return utc_now().strftime("%Y-%m-%d")


def load_json(path, default):
    if not os.path.exists(path):
        return default

    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)

    fd, temp_path = tempfile.mkstemp(
        prefix=".tmp_",
        suffix=".json",
        dir=directory
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(
                data,
                f,
                ensure_ascii=False,
                indent=2
            )
            f.flush()
            os.fsync(f.fileno())

        os.replace(temp_path, path)

    except Exception:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise


def fetch_url(url, timeout=30):
    req = urllib.request.Request(
        url,
        headers=HEADERS
    )

    with urllib.request.urlopen(
        req,
        timeout=timeout
    ) as response:
        return response.read().decode(
            "utf-8",
            errors="replace"
        )


def fetch_url_with_retry(url, timeout=30, attempts=3):
    delays = [15, 30]

    for attempt in range(attempts):
        try:
            return fetch_url(url, timeout=timeout)

        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == attempts - 1:
                raise

            retry_after = e.headers.get("Retry-After")
            if retry_after and retry_after.isdigit():
                delay = min(int(retry_after), 120)
            else:
                delay = delays[attempt]

            print(
                f"GDELT rate limit (429). "
                f"Waiting {delay} seconds before retry..."
            )
            time.sleep(delay)

    raise RuntimeError("GDELT request failed after retries.")


def stable_id(prefix, value):
    digest = hashlib.sha256(
        value.encode("utf-8")
    ).hexdigest()[:24]
    return f"{prefix}-{digest}"


def normalize_url(url):
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlparse(raw)
        scheme = "https" if parsed.scheme in ("http", "https") else parsed.scheme.lower()
        netloc = parsed.netloc.lower()
        if netloc.startswith("www."):
            netloc = netloc[4:]
        path = parsed.path.rstrip("/")
        kept_qs = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
            if not k.lower().startswith(("utm_", "fbclid", "gclid", "ref", "source"))
        ]
        query = urllib.parse.urlencode(kept_qs)
        return urllib.parse.urlunparse((scheme, netloc, path, "", query, ""))
    except Exception:
        return raw.lower().rstrip("/")


def format_display_date(date_string):
    try:
        dt = datetime.strptime(date_string[:10], "%Y-%m-%d")
        return dt.strftime("%b %d, %Y").replace(" 0", " ")
    except (ValueError, TypeError):
        return "Date unknown"


def classify_date_layer(date_value):
    if date_value and len(date_value) >= 4 and date_value[:4].isdigit():
        year = int(date_value[:4])
        if year < 1990:
            return "era_pre_1990"
        if year < 2020:
            return "era_1990_2019"
        if year < 2026:
            return "era_2020_2025"
        return "era_2026"
    return "era_pre_1990"


def extract_effective_date(item):
    raw_date = str(item.get("date") or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
        return raw_date

    sort_key = str(item.get("sort_key") or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", sort_key)
    if m:
        yyyy, mm, dd = m.group(1), m.group(2), m.group(3)
        if yyyy != "0000":
            mm_c = mm if re.fullmatch(r"(0[1-9]|1[0-2])", mm) else "01"
            dd_c = dd if re.fullmatch(r"(0[1-9]|[12][0-9]|3[01])", dd) else "01"
            return f"{yyyy}-{mm_c}-{dd_c}"

    uid = str(item.get("id") or "").strip()
    m = re.match(r"^(\d{4})(\d{2})(\d{2})-", uid)
    if m:
        yyyy, mm, dd = m.group(1), m.group(2), m.group(3)
        mm_c = mm if re.fullmatch(r"(0[1-9]|1[0-2])", mm) else "01"
        dd_c = dd if re.fullmatch(r"(0[1-9]|[12][0-9]|3[01])", dd) else "01"
        return f"{yyyy}-{mm_c}-{dd_c}"

    return ""


def normalize_item(item):
    if not isinstance(item, dict):
        raise ValueError("Invalid sighting record")

    item = dict(item)

    if not item.get("id"):
        canonical = json.dumps(item, ensure_ascii=False, sort_keys=True)
        item["id"] = stable_id("item", canonical)

    uid = str(item["id"]).strip()
    item["id"] = uid

    date_value = extract_effective_date(item)
    if date_value:
        item["date"] = date_value
        if not item.get("date_precision") or item.get("date_precision") == "unknown":
            item["date_precision"] = "inferred"
    else:
        item.pop("date", None)
        item["date_precision"] = item.get("date_precision") or "unknown"

    item["date_layer"] = classify_date_layer(date_value)

    if not item.get("date_display"):
        item["date_display"] = (
            format_display_date(date_value)
            if date_value
            else "Date unknown"
        )

    if not item.get("sort_key") or str(item.get("sort_key")).startswith("0000-00-00|"):
        sort_date = date_value or "0000-00-00"
        item["sort_key"] = f"{sort_date}|{item['date_precision']}|{uid}"

    return item


def load_ignored_ids():
    data = load_json(IGNORED_FILE, [])
    if not isinstance(data, list):
        raise ValueError("ignored_ids.json must contain a list")
    return {str(x).strip() for x in data if str(x).strip()}


def _tokenize_text(text):
    words = re.findall(r"[a-z]{4,}", (text or "").lower())
    return {w for w in words if w not in DEDUPE_STOPWORDS}


def _parse_iso_date(date_str):
    try:
        return datetime.strptime(str(date_str)[:10], "%Y-%m-%d")
    except (ValueError, TypeError):
        return None


def _is_generic_url(url):
    norm = normalize_url(url)
    generic_norms = {normalize_url(u) for u in GENERIC_URLS}
    if not norm or norm in generic_norms or norm.lower().endswith(".pdf"):
        return True
    return False


def _is_same_event(a, b):
    da = _parse_iso_date(a.get("date"))
    db = _parse_iso_date(b.get("date"))
    if not da or not db or abs((da - db).days) > 1:
        return False

    try:
        lat_a, lon_a = float(a.get("lat")), float(a.get("lon"))
        lat_b, lon_b = float(b.get("lat")), float(b.get("lon"))
    except (TypeError, ValueError):
        return False

    if math.hypot(lat_a - lat_b, lon_a - lon_b) > 0.35:
        return False

    wa = _tokenize_text(f"{a.get('summary', '')} {a.get('place', '')} {a.get('title', '')}")
    wb = _tokenize_text(f"{b.get('summary', '')} {b.get('place', '')} {b.get('title', '')}")
    if not wa or not wb:
        return False

    common = wa & wb
    similarity = len(common) / min(len(wa), len(wb))
    return len(common) >= 2 and similarity >= 0.40


def _record_priority(item):
    uid = str(item.get("id", ""))
    is_custom = 1 if uid.startswith("uwm-custom-") else 0
    is_not_rss = 0 if uid.startswith("rss-") else 1
    has_coords = 1 if (item.get("lat") is not None and item.get("lon") is not None) else 0
    summary_len = len(str(item.get("summary") or ""))
    return (is_custom, is_not_rss, has_coords, summary_len)


def _merge_missing_fields(target, donor):
    for field in ("title", "summary", "place", "country", "lat", "lon", "shape", "source_url", "date"):
        if (target.get(field) is None or str(target.get(field)).strip() == "") and (
            donor.get(field) is not None and str(donor.get(field)).strip() != ""
        ):
            target[field] = donor[field]
    return normalize_item(target)


def dedupe_sightings(items, ignored_ids):
    sorted_items = sorted(items, key=_record_priority, reverse=True)

    kept = []
    seen_ids = set()
    seen_urls = set()

    removed_ignored = 0
    removed_url = 0
    removed_similar = 0

    for item in sorted_items:
        uid = str(item.get("id", ""))
        raw_url = str(item.get("source_url") or "").strip()
        norm_url = normalize_url(raw_url)

        if uid in ignored_ids:
            removed_ignored += 1
            continue

        if uid in seen_ids:
            continue

        if not uid.startswith("uwm-custom-"):
            duplicate = None
            if not _is_generic_url(raw_url) and norm_url in seen_urls:
                for existing in kept:
                    if (normalize_url(existing.get("source_url")) == norm_url
                            and existing.get("date") == item.get("date")
                            and existing.get("lat") == item.get("lat")
                            and existing.get("lon") == item.get("lon")):
                        duplicate = existing
                        break
            if duplicate is not None:
                removed_url += 1
                _merge_missing_fields(duplicate, item)
                continue
            matched_existing = None
            for existing in kept:
                if _is_same_event(item, existing):
                    matched_existing = existing
                    break

            if matched_existing is not None:
                removed_similar += 1
                _merge_missing_fields(matched_existing, item)
                continue

        kept.append(dict(item))
        seen_ids.add(uid)
        if not _is_generic_url(raw_url):
            seen_urls.add(norm_url)

    print(
        f"Dedupe summary: removed {removed_ignored} ignored, "
        f"{removed_url} duplicate-URL, "
        f"{removed_similar} similar-event records."
    )
    return kept


def pull_uap_america():
    try:
        raw = fetch_url(UAP_AMERICA_URL)
        data = json.loads(raw)

        if not isinstance(data, dict):
            raise ValueError("Invalid UAP America response")

        records = data.get("items")
        if not isinstance(records, list):
            raise ValueError("UAP America items list missing")

        items = [normalize_item(r) for r in records if isinstance(r, dict)]
        dates = [
            str(x.get("date") or "")
            for x in items
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(x.get("date") or ""))
        ]
        max_date = max(dates) if dates else "none"
        print(f"UAP America: Retrieved {len(items)} records (latest date: {max_date}).")
        return items

    except Exception as e:
        print(f"UAP America fetch skipped: {e}")
        return None


def _parse_csv_records(raw_text, source_url):
    reader = csv.DictReader(io.StringIO(raw_text))
    records = []
    for row in reader:
        lat_raw = row.get("lat") or row.get("latitude")
        lon_raw = row.get("lon") or row.get("lng") or row.get("longitude")
        try:
            lat = float(lat_raw) if lat_raw not in (None, "") else None
            lon = float(lon_raw) if lon_raw not in (None, "") else None
        except ValueError:
            lat, lon = None, None
        date_val = str(row.get("date") or row.get("datetime") or "")[:10]
        title_val = str(row.get("title") or row.get("summary") or "").strip()
        place_val = str(row.get("place") or row.get("city") or "").strip()
        rid = str(row.get("id") or "").strip() or stable_id("hist", f"{source_url}|{date_val}|{place_val}|{title_val}")
        records.append({
            "id": rid,
            "date": date_val,
            "place": place_val,
            "country": str(row.get("country") or "").strip(),
            "category": str(row.get("category") or row.get("shape") or "UAP").strip(),
            "status": str(row.get("status") or "reported").strip().lower(),
            "summary": str(row.get("summary") or title_val).strip(),
            "lat": lat,
            "lon": lon,
            "source_name": str(row.get("source_name") or "Historical Archive").strip(),
            "source_url": str(row.get("source_url") or source_url).strip(),
        })
    return records


def pull_historical_sources():
    env_urls = [
        u.strip()
        for u in os.environ.get("UWM_HISTORICAL_URLS", "").split(",")
        if u.strip()
    ]
    urls = DEFAULT_HISTORICAL_URLS + env_urls
    if not urls:
        return []

    collected = []
    for url in urls:
        try:
            raw = fetch_url(url, timeout=45)
            parsed_records = []
            stripped = raw.lstrip()
            if stripped.startswith("{"):
                data = json.loads(raw)
                raw_items = data.get("items") if isinstance(data, dict) else []
                parsed_records = [r for r in (raw_items or []) if isinstance(r, dict)]
            elif stripped.startswith("["):
                data = json.loads(raw)
                parsed_records = [r for r in data if isinstance(r, dict)]
            else:
                parsed_records = _parse_csv_records(raw, url)

            normed = [normalize_item(r) for r in parsed_records]
            collected.extend(normed)
            print(f"Historical source ({url}): Retrieved {len(normed)} records.")
        except Exception as e:
            print(f"Historical source skipped ({url}): {e}")
    return collected


def is_relevant_news(article):
    if not isinstance(article, dict):
        return False

    title = str(article.get("title") or "").strip().lower()
    source_url = str(article.get("source_url") or "").strip().lower()
    text = f"{title} {source_url}"

    if not title:
        return False

    for pattern in [r"\blike a ufo\b", r"\blooks like a ufo\b", r"\bkuin ufo\b", r"\bas a ufo\b"]:
        if re.search(pattern, text):
            return False

    direct_patterns = [
        r"\bufo\b", r"\buap\b", r"\bunidentified flying object\b",
        r"\bunidentified aerial phenomenon\b", r"\bunidentified anomalous phenomenon\b",
        r"\bflying saucer\b", r"\bovni\b", r"\bovnis\b",
        r"\bavvistamento ufo\b", r"\bavistamiento ovni\b"
    ]
    has_direct_term = any(re.search(p, text) for p in direct_patterns)

    context_patterns = [
        r"\bsighting", r"\bsighted\b", r"\bseen\b", r"\bspotted\b",
        r"\breported\b", r"\breport\b", r"\bencounter", r"\binvestigat",
        r"\bobject", r"\bcraft\b", r"\blights\b", r"\bphenomen",
        r"\bincident\b", r"\btestimony\b", r"\bwitness", r"\bvideo\b",
        r"\bfootage\b", r"\bmilitary\b", r"\bpilot\b", r"\bgovernment\b",
        r"\bcongress\b", r"\bhearing\b", r"\bdisclosure\b",
        r"\bavistamiento", r"\bavvistamento", r"\bosservazione",
        r"\bobservacion", r"\bobservação"
    ]
    has_context = any(re.search(p, text) for p in context_patterns)

    if has_direct_term and has_context:
        return True

    has_triangle = any(re.search(p, text) for p in [r"\btriangle\b", r"\btriangular\b"])
    has_triangle_context = any(
        re.search(p, text)
        for p in [r"\bsighting", r"\breported\b", r"\bobject", r"\bcraft\b", r"\blights\b", r"\bwitness"]
    )
    return has_triangle and has_triangle_context


def pull_gdelt_news():
    params = {
        "query": GDELT_QUERY,
        "mode": "ArtList",
        "format": "json",
        "timespan": "7d",
        "maxrecords": 50,
        "sort": "DateDesc"
    }
    url = GDELT_DOC_URL + "?" + urllib.parse.urlencode(params)

    try:
        raw = fetch_url_with_retry(url, timeout=30, attempts=3)
        data = json.loads(raw)

        if not isinstance(data, dict):
            raise ValueError("Invalid GDELT response")

        articles_data = data.get("articles")
        if not isinstance(articles_data, list):
            raise ValueError("GDELT articles list missing")

        articles = []
        rejected = 0
        collected_at = utc_now().isoformat()

        for article in articles_data:
            if not isinstance(article, dict):
                continue

            title = str(article.get("title") or "").strip()
            source_url = str(article.get("url") or "").strip()

            if not title or not source_url:
                rejected += 1
                continue

            parsed_url = urlparse(source_url)
            if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
                rejected += 1
                continue

            if not is_relevant_news({"title": title, "source_url": source_url}):
                rejected += 1
                continue

            norm_url = normalize_url(source_url)
            articles.append({
                "id": stable_id("gdelt-news", norm_url or source_url),
                "title": title,
                "source_url": source_url,
                "source_name": article.get("domain"),
                "gdelt_seen_at": article.get("seendate"),
                "source_country": article.get("sourcecountry"),
                "language": article.get("language"),
                "collected_at": collected_at,
                "record_type": "news",
                "map_location_verified": False
            })

        print(f"GDELT: Retrieved {len(articles)} relevant news articles.")
        print(f"GDELT: Rejected {rejected} irrelevant or invalid articles.")
        return articles

    except Exception as e:
        print(f"GDELT news fetch error: {e}")
        return None


def load_existing_sightings():
    data = load_json(ARCHIVE_FILE, {"items": []})
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError("sightings.json must contain an object with items list")
    return data["items"]


def load_existing_era_layers():
    persisted = []
    for layer_name, path in ERA_FILES.items():
        data = load_json(path, {"items": []})
        raw_items = data.get("items") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        for r in raw_items or []:
            if isinstance(r, dict):
                item = dict(r)
                item.setdefault("date_layer", layer_name)
                persisted.append(item)
    return persisted


def load_custom_reports():
    data = load_json(CUSTOM_FILE, [])
    if not isinstance(data, list):
        raise ValueError("custom_reports.json must contain a list")
    return data


def load_existing_news():
    data = load_json(GDELT_NEWS_FILE, {"articles": []})
    if not isinstance(data, dict) or not isinstance(data.get("articles"), list):
        raise ValueError("gdelt_news.json must contain an object with articles list")
    return data["articles"]


def export_map_layers(all_items):
    updated = today_string()
    grouped = {
        "era_pre_1990": [],
        "era_1990_2019": [],
        "era_2020_2025": [],
        "era_2026": [],
    }

    for item in all_items:
        layer = item.get("date_layer") or classify_date_layer(str(item.get("date") or ""))
        grouped.setdefault(layer, []).append(item)

    recent_items = all_items[:INITIAL_LIMIT]

    save_json(
        os.path.join(LAYERS_DIR, "recent_500.json"),
        {
            "updated": updated,
            "layer": "recent_500",
            "count": len(recent_items),
            "items": recent_items,
        },
    )

    manifest_layers = {
        "recent_500": {
            "file": "layers/recent_500.json",
            "count": len(recent_items),
            "default_on": True,
        }
    }

    for layer_name, records in grouped.items():
        records_sorted = sorted(
            records,
            key=lambda x: str(x.get("sort_key", "")),
            reverse=True
        )
        filename = f"{layer_name}.json"
        save_json(
            os.path.join(LAYERS_DIR, filename),
            {
                "updated": updated,
                "layer": layer_name,
                "count": len(records_sorted),
                "items": records_sorted,
            },
        )
        manifest_layers[layer_name] = {
            "file": f"layers/{filename}",
            "count": len(records_sorted),
            "default_on": False,
        }

    save_json(
        os.path.join(LAYERS_DIR, "manifest.json"),
        {
            "updated": updated,
            "total_count": len(all_items),
            "layers": manifest_layers,
        },
    )
    print(f"Exported map layers to {LAYERS_DIR}/ (recent_500={len(recent_items)}).")


def main():
    existing_items = load_existing_sightings()
    persisted_era_items = load_existing_era_layers()
    custom_items = load_custom_reports()
    existing_news = load_existing_news()
    ignored_ids = load_ignored_ids()

    print(f"Loaded {len(ignored_ids)} ignored IDs.")

    merged = {}
    for item in persisted_era_items + existing_items:
        normalized = normalize_item(item)
        uid = str(normalized["id"])
        if uid in merged:
            merged[uid] = _merge_missing_fields(merged[uid], normalized)
        else:
            merged[uid] = normalized

    print(f"Existing archive + era layers: {len(merged)} records.")

    uap_items = pull_uap_america()
    if uap_items is not None:
        for item in uap_items:
            uid = str(item["id"])
            if uid in merged:
                merged[uid] = _merge_missing_fields(item, merged[uid])
            else:
                merged[uid] = item

    historical_items = pull_historical_sources()
    for item in historical_items:
        uid = str(item["id"])
        if uid in merged:
            merged[uid] = _merge_missing_fields(merged[uid], item)
        else:
            merged[uid] = item

    for item in custom_items:
        normalized = normalize_item(item)
        uid = str(normalized["id"])
        if uid in merged:
            merged[uid] = _merge_missing_fields(normalized, merged[uid])
        else:
            merged[uid] = normalized

    cleaned_items = dedupe_sightings(list(merged.values()), ignored_ids)

    all_items = sorted(
        cleaned_items,
        key=lambda x: str(x.get("sort_key", "")),
        reverse=True
    )

    countries = sorted({
        item.get("country")
        for item in all_items
        if item.get("country")
    })

    output = {
        "updated": today_string(),
        "count": len(all_items),
        "countries": len(countries),
        "items": all_items
    }

    save_json(ARCHIVE_FILE, output)
    print(f"Saved {len(all_items)} total archived sightings.")

    export_map_layers(all_items)

    news_merged = {}
    for article in existing_news:
        if isinstance(article, dict) and article.get("id") and is_relevant_news(article):
            key = normalize_url(article.get("source_url")) or str(article["id"])
            news_merged[key] = article

    print(f"Existing relevant news: {len(news_merged)} articles.")

    new_articles = pull_gdelt_news()
    if new_articles is not None:
        for article in new_articles:
            key = normalize_url(article.get("source_url")) or str(article["id"])
            news_merged[key] = article

    all_news = sorted(
        news_merged.values(),
        key=lambda x: str(x.get("gdelt_seen_at") or ""),
        reverse=True
    )

    news_output = {
        "updated": today_string(),
        "count": len(all_news),
        "articles": all_news
    }

    save_json(GDELT_NEWS_FILE, news_output)
    print(f"Saved {len(all_news)} total relevant GDELT news articles.")


if __name__ == "__main__":
    main()
