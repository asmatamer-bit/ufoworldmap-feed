import json
import math
import os
import re
import hashlib
import tempfile
import urllib.request
import urllib.parse
import urllib.error
import time

from datetime import datetime, timezone
from urllib.parse import urlparse


ARCHIVE_FILE = "sightings.json"
CUSTOM_FILE = "custom_reports.json"
GDELT_NEWS_FILE = "gdelt_news.json"
IGNORED_FILE = "ignored_ids.json"

UAP_AMERICA_URL = (
    "https://uapamericatv.com/data/downloads/sightings.json"
)

GDELT_DOC_URL = (
    "https://api.gdeltproject.org/api/v2/doc/doc"
)

GDELT_QUERY = (
    '(UFO OR UAP OR "unidentified flying object" '
    'OR "unidentified aerial phenomenon" '
    'OR "flying saucer" OR "mysterious lights")'
)

HEADERS = {
    "User-Agent": "UFOWorldMapBot/4.2 (+https://ufoworldmap.com)"
}

# List/archive pages shared by multiple distinct incidents (do NOT dedupe by URL)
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


# --------------------------------------------------
# GENERAL FUNCTIONS
# --------------------------------------------------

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


# --------------------------------------------------
# GDELT RETRY SYSTEM
# --------------------------------------------------

def fetch_url_with_retry(url, timeout=30, attempts=3):
    delays = [15, 30]

    for attempt in range(attempts):
        try:
            return fetch_url(url, timeout=timeout)

        except urllib.error.HTTPError as e:

            if e.code != 429:
                raise

            if attempt == attempts - 1:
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

    raise RuntimeError(
        "GDELT request failed after retries."
    )


# --------------------------------------------------
# STABLE RECORD IDENTIFIERS
# --------------------------------------------------

def stable_id(prefix, value):
    digest = hashlib.sha256(
        value.encode("utf-8")
    ).hexdigest()[:24]

    return f"{prefix}-{digest}"


# --------------------------------------------------
# SIGHTING NORMALIZATION
# --------------------------------------------------

def format_display_date(date_string):
    try:
        dt = datetime.strptime(
            date_string[:10],
            "%Y-%m-%d"
        )

        return dt.strftime(
            "%b %d, %Y"
        ).replace(" 0", " ")

    except (ValueError, TypeError):
        return "Date unknown"


def normalize_item(item):
    if not isinstance(item, dict):
        raise ValueError("Invalid sighting record")

    item = dict(item)

    if not item.get("id"):
        canonical = json.dumps(
            item,
            ensure_ascii=False,
            sort_keys=True
        )

        item["id"] = stable_id(
            "item",
            canonical
        )

    uid = str(item["id"])

    date_value = str(
        item.get("date") or ""
    ).strip()

    if not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}",
        date_value
    ):
        date_value = ""

    if date_value:
        item["date"] = date_value
    else:
        item.pop("date", None)

    item["date_precision"] = (
        item.get("date_precision") or "unknown"
    )

    if not item.get("date_display"):
        item["date_display"] = (
            format_display_date(date_value)
            if date_value
            else "Date unknown"
        )

    if not item.get("sort_key"):
        sort_date = date_value or "0000-00-00"

        item["sort_key"] = (
            f"{sort_date}|{item['date_precision']}|{uid}"
        )

    return item


# --------------------------------------------------
# DEDUPLICATION SYSTEM
# --------------------------------------------------

def load_ignored_ids():
    data = load_json(IGNORED_FILE, [])

    if not isinstance(data, list):
        raise ValueError(
            "ignored_ids.json must contain a list"
        )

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
    if not url:
        return True
    if url in GENERIC_URLS:
        return True
    if url.lower().endswith(".pdf"):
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

    # ~35 km proximity threshold
    if math.hypot(lat_a - lat_b, lon_a - lon_b) > 0.35:
        return False

    wa = _tokenize_text(
        f"{a.get('summary', '')} {a.get('place', '')}"
    )
    wb = _tokenize_text(
        f"{b.get('summary', '')} {b.get('place', '')}"
    )
    if not wa or not wb:
        return False

    common = wa & wb
    similarity = len(common) / min(len(wa), len(wb))

    return len(common) >= 2 and similarity >= 0.40


def _record_priority(item):
    uid = str(item.get("id", ""))
    is_custom = 1 if uid.startswith("uwm-custom-") else 0
    is_not_rss = 0 if uid.startswith("rss-") else 1
    summary_len = len(str(item.get("summary") or ""))
    return (is_custom, is_not_rss, summary_len)


def dedupe_sightings(items, ignored_ids):
    sorted_items = sorted(
        items,
        key=_record_priority,
        reverse=True
    )

    kept = []
    seen_ids = set()
    seen_urls = set()

    removed_ignored = 0
    removed_url = 0
    removed_similar = 0

    for item in sorted_items:
        uid = str(item.get("id", ""))
        url = str(item.get("source_url") or "").strip()

        if uid in ignored_ids:
            removed_ignored += 1
            continue

        if uid in seen_ids:
            continue

        # Always keep custom user reports even if close to another report
        if not uid.startswith("uwm-custom-"):
            if not _is_generic_url(url) and url in seen_urls:
                removed_url += 1
                continue

            if any(_is_same_event(item, existing) for existing in kept):
                removed_similar += 1
                continue

        kept.append(item)
        seen_ids.add(uid)
        if not _is_generic_url(url):
            seen_urls.add(url)

    print(
        f"Dedupe summary: removed {removed_ignored} ignored, "
        f"{removed_url} duplicate-URL, "
        f"{removed_similar} similar-event records."
    )

    return kept


# --------------------------------------------------
# UAP AMERICA SOURCE
# --------------------------------------------------

def pull_uap_america():
    try:
        raw = fetch_url(UAP_AMERICA_URL)
        data = json.loads(raw)

        if not isinstance(data, dict):
            raise ValueError(
                "Invalid UAP America response"
            )

        records = data.get("items")

        if not isinstance(records, list):
            raise ValueError(
                "UAP America items list missing"
            )

        items = []

        for record in records:
            if isinstance(record, dict):
                items.append(
                    normalize_item(record)
                )

        print(
            f"UAP America: Retrieved {len(items)} records."
        )

        return items

    except Exception as e:
        print(
            f"UAP America fetch skipped: {e}"
        )

        return None


# --------------------------------------------------
# UFO / UAP NEWS RELEVANCE FILTER
# --------------------------------------------------

def is_relevant_news(article):

    if not isinstance(article, dict):
        return False

    title = str(
        article.get("title") or ""
    ).strip().lower()

    source_url = str(
        article.get("source_url") or ""
    ).strip().lower()

    text = f"{title} {source_url}"

    if not title:
        return False

    metaphor_patterns = [
        r"\blike a ufo\b",
        r"\blooks like a ufo\b",
        r"\bkuin ufo\b",
        r"\bas a ufo\b"
    ]

    for pattern in metaphor_patterns:
        if re.search(pattern, text):
            return False

    direct_patterns = [
        r"\bufo\b",
        r"\buap\b",
        r"\bunidentified flying object\b",
        r"\bunidentified aerial phenomenon\b",
        r"\bunidentified anomalous phenomenon\b",
        r"\bflying saucer\b",
        r"\bovni\b",
        r"\bovnis\b",
        r"\bavvistamento ufo\b",
        r"\bavistamiento ovni\b"
    ]

    has_direct_term = any(
        re.search(pattern, text)
        for pattern in direct_patterns
    )

    context_patterns = [
        r"\bsighting",
        r"\bsighted\b",
        r"\bseen\b",
        r"\bspotted\b",
        r"\breported\b",
        r"\breport\b",
        r"\bencounter",
        r"\binvestigat",
        r"\bobject",
        r"\bcraft\b",
        r"\blights\b",
        r"\bphenomen",
        r"\bincident\b",
        r"\btestimony\b",
        r"\bwitness",
        r"\bvideo\b",
        r"\bfootage\b",
        r"\bmilitary\b",
        r"\bpilot\b",
        r"\bgovernment\b",
        r"\bcongress\b",
        r"\bhearing\b",
        r"\bdisclosure\b",
        r"\bavistamiento",
        r"\bavvistamento",
        r"\bosservazione",
        r"\bobservacion",
        r"\bobservação"
    ]

    has_context = any(
        re.search(pattern, text)
        for pattern in context_patterns
    )

    if has_direct_term and has_context:
        return True

    triangle_patterns = [
        r"\btriangle\b",
        r"\btriangular\b"
    ]

    sighting_patterns = [
        r"\bsighting",
        r"\breported\b",
        r"\bobject",
        r"\bcraft\b",
        r"\blights\b",
        r"\bwitness"
    ]

    has_triangle = any(
        re.search(pattern, text)
        for pattern in triangle_patterns
    )

    has_triangle_context = any(
        re.search(pattern, text)
        for pattern in sighting_patterns
    )

    if has_triangle and has_triangle_context:
        return True

    return False


# --------------------------------------------------
# GDELT NEWS SOURCE
# --------------------------------------------------

def pull_gdelt_news():

    params = {
        "query": GDELT_QUERY,
        "mode": "ArtList",
        "format": "json",
        "timespan": "7d",
        "maxrecords": 50,
        "sort": "DateDesc"
    }

    url = (
        GDELT_DOC_URL
        + "?"
        + urllib.parse.urlencode(params)
    )

    try:
        raw = fetch_url_with_retry(
            url,
            timeout=30,
            attempts=3
        )

        data = json.loads(raw)

        if not isinstance(data, dict):
            raise ValueError(
                "Invalid GDELT response"
            )

        articles_data = data.get("articles")

        if not isinstance(articles_data, list):
            raise ValueError(
                "GDELT articles list missing"
            )

        articles = []
        rejected = 0

        collected_at = utc_now().isoformat()

        for article in articles_data:

            if not isinstance(article, dict):
                continue

            title = str(
                article.get("title") or ""
            ).strip()

            source_url = str(
                article.get("url") or ""
            ).strip()

            if not title or not source_url:
                rejected += 1
                continue

            parsed_url = urlparse(source_url)

            if parsed_url.scheme not in ("http", "https"):
                rejected += 1
                continue

            if not parsed_url.netloc:
                rejected += 1
                continue

            candidate = {
                "title": title,
                "source_url": source_url
            }

            if not is_relevant_news(candidate):
                rejected += 1
                continue

            uid = stable_id(
                "gdelt-news",
                source_url
            )

            articles.append({
                "id": uid,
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

        print(
            f"GDELT: Retrieved {len(articles)} relevant news articles."
        )

        print(
            f"GDELT: Rejected {rejected} irrelevant or invalid articles."
        )

        return articles

    except Exception as e:
        print(
            f"GDELT news fetch error: {e}"
        )

        return None


# --------------------------------------------------
# EXISTING ARCHIVE VALIDATION
# --------------------------------------------------

def load_existing_sightings():

    data = load_json(
        ARCHIVE_FILE,
        {"items": []}
    )

    if not isinstance(data, dict):
        raise ValueError(
            "sightings.json must contain an object"
        )

    items = data.get("items")

    if not isinstance(items, list):
        raise ValueError(
            "sightings.json items must be a list"
        )

    return items


def load_custom_reports():

    data = load_json(
        CUSTOM_FILE,
        []
    )

    if not isinstance(data, list):
        raise ValueError(
            "custom_reports.json must contain a list"
        )

    return data


def load_existing_news():

    data = load_json(
        GDELT_NEWS_FILE,
        {"articles": []}
    )

    if not isinstance(data, dict):
        raise ValueError(
            "gdelt_news.json must contain an object"
        )

    articles = data.get("articles")

    if not isinstance(articles, list):
        raise ValueError(
            "gdelt_news.json articles must be a list"
        )

    return articles


# --------------------------------------------------
# MAIN ARCHIVER
# --------------------------------------------------

def main():

    # Load all existing files before writing anything.
    existing_items = load_existing_sightings()
    custom_items = load_custom_reports()
    existing_news = load_existing_news()
    ignored_ids = load_ignored_ids()

    print(
        f"Loaded {len(ignored_ids)} ignored IDs."
    )

    # Merge existing sightings.
    merged = {}

    for item in existing_items:

        normalized = normalize_item(item)

        merged[str(normalized["id"])] = normalized

    print(
        f"Existing archive: {len(merged)} records."
    )

    # Update from UAP America.
    uap_items = pull_uap_america()

    if uap_items is not None:

        for item in uap_items:

            merged[str(item["id"])] = item

    # Preserve custom user reports.
    for item in custom_items:

        normalized = normalize_item(item)

        merged[str(normalized["id"])] = normalized

    # Permanently deduplicate & apply ignored_ids blocklist.
    cleaned_items = dedupe_sightings(
        list(merged.values()),
        ignored_ids
    )

    # Build sightings archive.
    all_items = sorted(
        cleaned_items,
        key=lambda x: str(
            x.get("sort_key", "")
        ),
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

    save_json(
        ARCHIVE_FILE,
        output
    )

    print(
        f"Saved {len(all_items)} total archived sightings."
    )

    # --------------------------------------------------
    # MERGE AND CLEAN GDELT NEWS
    # --------------------------------------------------

    news_merged = {}

    for article in existing_news:

        if not isinstance(article, dict):
            continue

        if not article.get("id"):
            continue

        if not is_relevant_news(article):
            continue

        news_merged[str(article["id"])] = article

    print(
        f"Existing relevant news: {len(news_merged)} articles."
    )

    new_articles = pull_gdelt_news()

    if new_articles is not None:

        for article in new_articles:

            news_merged[str(article["id"])] = article

    all_news = sorted(
        news_merged.values(),
        key=lambda x: str(
            x.get("gdelt_seen_at") or ""
        ),
        reverse=True
    )

    news_output = {
        "updated": today_string(),
        "count": len(all_news),
        "articles": all_news
    }

    save_json(
        GDELT_NEWS_FILE,
        news_output
    )

    print(
        f"Saved {len(all_news)} total relevant GDELT news articles."
    )


if __name__ == "__main__":
    main()
