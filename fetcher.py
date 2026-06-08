"""
Layer 2 - Fetcher
Fetches only the latest stories from newsletters via RSS or web scraping.
Enforces a strict cutoff window so only recent editions are included.
Filters against sent-story caches, but only marks stories after delivery.

Fixes applied:
  - Issue 1: Discovery cache for web scraping date enforcement
  - Issue 3: Parallel fetching via ThreadPoolExecutor
  - Issue 4: 30-day rolling pruning on JSON caches
  - Issue 5: Retry-enabled requests.Session
  - Issue 6: Specific exception handling
  - Issue 7: Path anchoring via __file__
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import feedparser
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# ---------------------------------------------------------------------------
# Issue 7 — Anchor all paths to the script's own directory
# ---------------------------------------------------------------------------
_SCRIPT_DIR = Path(__file__).parent.resolve()

SEEN_URLS_FILE = _SCRIPT_DIR / "seen_urls.json"
SEEN_FINGERPRINTS_FILE = _SCRIPT_DIR / "seen_article_fingerprints.json"
DISCOVERY_CACHE_FILE = _SCRIPT_DIR / "discovery_cache.json"

CUTOFF_DAYS = 4
PRUNE_AFTER_DAYS = 30
MAX_WORKERS = 5
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)
TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "utm_id", "fbclid", "gclid", "mc_cid", "mc_eid", "igshid", "ref",
}
STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "from",
    "with", "by", "at", "is", "are", "as", "that", "this", "new", "startup",
    "startups", "company", "companies", "raises", "raise", "funding",
}

# Matches date patterns like /2026/06/03/ or /2026-06-03/ in URL paths
_URL_DATE_RE = re.compile(r"/(\d{4})[/-](\d{2})[/-](\d{2})/")


# ---------------------------------------------------------------------------
# URL normalization and fingerprinting (unchanged logic)
# ---------------------------------------------------------------------------

def normalize_url(url):
    """Return a stable URL key by removing fragments and common tracking params."""
    if not url:
        return ""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return url.strip()

    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in TRACKING_PARAMS
    ]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((
        parts.scheme.lower(),
        parts.netloc.lower(),
        path,
        urlencode(query, doseq=True),
        "",
    ))


def fingerprint_title(title):
    """Create a compact title key to catch the same article through another URL."""
    words = re.findall(r"[a-z0-9]+", (title or "").lower())
    useful_words = [word for word in words if word not in STOPWORDS and len(word) > 2]
    return " ".join(useful_words[:12])


def story_fingerprint(story):
    return fingerprint_title(story.get("title", ""))


# ---------------------------------------------------------------------------
# Issue 5 — Resilient HTTP session with automatic retries
# ---------------------------------------------------------------------------

def _build_session():
    """Create a requests Session with automatic retries and exponential backoff."""
    session = requests.Session()
    retries = Retry(
        total=3,
        backoff_factor=1,                                  # 1s, 2s, 4s
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
    )
    adapter = HTTPAdapter(max_retries=retries)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9",
        "Accept-Language": "en-US,en;q=0.9",
    })
    return session


# ---------------------------------------------------------------------------
# Issue 4 — Timestamped JSON caches with 30-day rolling prune
# ---------------------------------------------------------------------------

def _load_seen_cache(path):
    """Load a key → ISO-timestamp mapping, auto-migrating old flat-list format."""
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                # Migrate old flat-list format: assign current timestamp
                now = datetime.now(timezone.utc).isoformat()
                return {str(item): now for item in data if item}
            if isinstance(data, dict):
                return data
        except (json.JSONDecodeError, ValueError):
            pass
    return {}


def _save_seen_cache(path, cache):
    """Save cache, pruning entries older than PRUNE_AFTER_DAYS."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=PRUNE_AFTER_DAYS)
    pruned = {}
    for key, ts in cache.items():
        try:
            if datetime.fromisoformat(ts) >= cutoff:
                pruned[key] = ts
        except (ValueError, TypeError):
            pruned[key] = ts          # keep entries with unparsable timestamps
    if len(cache) > len(pruned):
        print(f"  Pruned {len(cache) - len(pruned)} stale entries from {path.name}")
    path.write_text(json.dumps(pruned, indent=2), encoding="utf-8")


def load_seen_urls():
    """Load normalized URLs already delivered in previous digests."""
    cache = _load_seen_cache(SEEN_URLS_FILE)
    return {normalize_url(url) for url in cache.keys()}


def load_seen_fingerprints():
    """Load title fingerprints already delivered in previous digests."""
    cache = _load_seen_cache(SEEN_FINGERPRINTS_FILE)
    return set(cache.keys())


def save_sent_stories(stories):
    """Persist only the stories that were actually included in a sent issue."""
    url_cache = _load_seen_cache(SEEN_URLS_FILE)
    fp_cache = _load_seen_cache(SEEN_FINGERPRINTS_FILE)
    now = datetime.now(timezone.utc).isoformat()

    for story in stories:
        url_key = normalize_url(story.get("url", ""))
        title_key = story_fingerprint(story)
        if url_key:
            url_cache[url_key] = now
        if title_key:
            fp_cache[title_key] = now

    _save_seen_cache(SEEN_URLS_FILE, url_cache)
    _save_seen_cache(SEEN_FINGERPRINTS_FILE, fp_cache)
    print(f"Updated sent-story caches with {len(stories)} delivered stories")


def is_seen_story(story, seen_urls=None, seen_fingerprints=None):
    seen_urls = seen_urls if seen_urls is not None else load_seen_urls()
    seen_fingerprints = (
        seen_fingerprints
        if seen_fingerprints is not None
        else load_seen_fingerprints()
    )
    url_key = normalize_url(story.get("url", ""))
    title_key = story_fingerprint(story)
    return (
        (url_key and url_key in seen_urls)
        or (title_key and title_key in seen_fingerprints)
    )


def dedupe_stories(stories, include_seen=False):
    """
    Remove exact URL duplicates, title-level duplicates, and optionally anything
    that has appeared in a previous delivered newsletter.
    """
    seen_urls = load_seen_urls() if include_seen else set()
    seen_fingerprints = load_seen_fingerprints() if include_seen else set()
    batch_urls = set()
    batch_fingerprints = set()
    unique = []

    for story in stories:
        url_key = normalize_url(story.get("url", ""))
        title_key = story_fingerprint(story)
        if not url_key or not story.get("title"):
            continue
        if url_key in seen_urls or url_key in batch_urls:
            continue
        if title_key and (title_key in seen_fingerprints or title_key in batch_fingerprints):
            continue
        batch_urls.add(url_key)
        if title_key:
            batch_fingerprints.add(title_key)
        unique.append(story)

    return unique


# ---------------------------------------------------------------------------
# Issue 1 — Discovery cache for web scraping date enforcement
# ---------------------------------------------------------------------------

def _load_discovery_cache():
    """Load the URL → first-seen-timestamp mapping for web-scraped links."""
    if DISCOVERY_CACHE_FILE.exists():
        try:
            data = json.loads(DISCOVERY_CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (json.JSONDecodeError, ValueError):
            pass
    return {}


def _save_discovery_cache(cache):
    """Save discovery cache, pruning entries older than PRUNE_AFTER_DAYS."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=PRUNE_AFTER_DAYS)
    pruned = {}
    for key, ts in cache.items():
        try:
            if datetime.fromisoformat(ts) >= cutoff:
                pruned[key] = ts
        except (ValueError, TypeError):
            pruned[key] = ts
    DISCOVERY_CACHE_FILE.write_text(json.dumps(pruned, indent=2), encoding="utf-8")


def _extract_url_date(url):
    """Try to extract a publication date from the URL path (e.g. /2026/06/03/)."""
    match = _URL_DATE_RE.search(url)
    if match:
        try:
            return datetime(
                int(match.group(1)), int(match.group(2)), int(match.group(3)),
                tzinfo=timezone.utc,
            )
        except ValueError:
            pass
    return None


def _filter_by_discovery_date(stories, cutoff):
    """
    Remove web-scraped stories first seen before the cutoff window.
    Also rejects stories whose URL contains an embedded date older than cutoff.
    Called once from fetch_all after all threads complete (thread-safe).
    """
    cache = _load_discovery_cache()
    now_iso = datetime.now(timezone.utc).isoformat()
    filtered = []

    for story in stories:
        url_key = normalize_url(story["url"])

        # Signal 1: date embedded in the URL itself
        url_date = _extract_url_date(story["url"])
        if url_date and url_date < cutoff:
            continue

        # Signal 2: first-discovery timestamp
        if url_key not in cache:
            cache[url_key] = now_iso

        try:
            discovered = datetime.fromisoformat(cache[url_key])
            if discovered < cutoff:
                continue
        except (ValueError, TypeError):
            pass  # keep stories with unparsable timestamps

        filtered.append(story)

    _save_discovery_cache(cache)
    return filtered


# ---------------------------------------------------------------------------
# RSS fetcher (Issue 5 + 6: uses session, specific exceptions)
# ---------------------------------------------------------------------------

def fetch_rss(source, seen_urls, cutoff, session):
    """
    Parse an RSS/Atom feed and return only stories newer than the cutoff
    that have not already been delivered.
    """
    stories = []
    try:
        resp = session.get(source["url"], timeout=15)
        resp.raise_for_status()
        feed = feedparser.parse(resp.content)

        if feed.bozo and not feed.entries:
            print(f"  Warning: RSS parse issue for {source['name']}: {feed.bozo_exception}")
            return stories

        for entry in feed.entries:
            link = entry.get("link", "").strip()
            if not link or normalize_url(link) in seen_urls:
                continue

            published = entry.get("published_parsed") or entry.get("updated_parsed")
            if published:
                try:
                    pub_dt = datetime(*published[:6], tzinfo=timezone.utc)
                    if pub_dt < cutoff:
                        continue
                except (ValueError, TypeError):
                    pass

            title = entry.get("title", "").strip()
            summary = entry.get("summary", "") or entry.get("description", "")
            if summary:
                summary = BeautifulSoup(summary, "html.parser").get_text(strip=True)[:800]

            if not title:
                continue

            stories.append({
                "title": title,
                "summary": summary,
                "url": link,
                "source": source["name"],
            })

    except requests.exceptions.RequestException as e:
        print(f"  Error fetching RSS for {source['name']}: {e}")

    return stories


# ---------------------------------------------------------------------------
# Web scraper (Issue 5 + 6: uses session, specific exceptions)
# ---------------------------------------------------------------------------

def fetch_web(source, seen_urls, session):
    """
    Scrape a web page for article links. Extracts links with meaningful
    anchor text that have not already been delivered.
    Discovery-date filtering is applied later in fetch_all (thread-safe).
    """
    stories = []
    try:
        response = session.get(source["url"], timeout=15)
        response.raise_for_status()

        soup = BeautifulSoup(response.content, "html.parser")

        for tag in soup.find_all(["nav", "footer", "aside", "header"]):
            tag.decompose()

        seen_titles = set()
        for a in soup.find_all("a", href=True)[:80]:
            href = a["href"].strip()

            if href.startswith("/"):
                href = urljoin(source["url"], href)

            if not href.startswith("http") or normalize_url(href) in seen_urls:
                continue

            skip_patterns = [
                "/tag/", "/category/", "/author/", "/page/",
                "/login", "/signup", "/subscribe", "/about",
                "/contact", "/privacy", "/terms", "javascript:",
                "#", "/cdn-cgi/", ".css", ".js", ".png", ".jpg",
            ]
            if any(pat in href.lower() for pat in skip_patterns):
                continue

            text = a.get_text(strip=True)
            if len(text) < 25 or len(text) > 300:
                continue

            title_key = fingerprint_title(text)
            if title_key in seen_titles:
                continue
            seen_titles.add(title_key)

            stories.append({
                "title": text[:200],
                "summary": "",
                "url": href,
                "source": source["name"],
                "_web": True,            # internal marker for discovery filtering
            })

        stories = stories[:15]

    except requests.exceptions.RequestException as e:
        print(f"  Warning: failed to fetch {source['name']}: {e}")

    return stories


# ---------------------------------------------------------------------------
# Issue 3 — Parallel fetch orchestrator
# ---------------------------------------------------------------------------

def fetch_all(sources):
    """
    Fetch only the latest stories from all sources in parallel.
    - RSS: strict date cutoff
    - Web: discovery cache + URL date extraction for temporal filtering
    - Both: skip stories already delivered in a previous newsletter
    """
    seen_urls = load_seen_urls()
    seen_fingerprints = load_seen_fingerprints()
    cutoff = datetime.now(timezone.utc) - timedelta(days=CUTOFF_DAYS)
    session = _build_session()
    all_stories = []

    print(f"Cutoff date: {cutoff.strftime('%Y-%m-%d %H:%M UTC')} (last {CUTOFF_DAYS} days only)")
    print(f"Already sent: {len(seen_urls)} URLs and {len(seen_fingerprints)} title fingerprints")
    print("-" * 50)

    def _fetch_one(source):
        if source["type"] == "rss":
            return source, fetch_rss(source, seen_urls, cutoff, session)
        else:
            return source, fetch_web(source, seen_urls, session)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(_fetch_one, src): src for src in sources}
        for future in as_completed(futures):
            src = futures[future]
            try:
                source, items = future.result()
                print(f"Fetched: {source['name']} → {len(items)} new stories")
                all_stories.extend(items)
            except Exception as e:
                print(f"  Error fetching {src['name']}: {e}")

    # Issue 1 — Apply discovery-date filtering to web-scraped stories
    # (done here, outside threads, for thread safety)
    web_stories = [s for s in all_stories if s.get("_web")]
    rss_stories = [s for s in all_stories if not s.get("_web")]
    web_stories = _filter_by_discovery_date(web_stories, cutoff)

    # Clean internal markers before returning
    for s in web_stories:
        s.pop("_web", None)

    all_stories = rss_stories + web_stories

    all_stories = [
        story
        for story in dedupe_stories(all_stories, include_seen=True)
        if not is_seen_story(story, seen_urls, seen_fingerprints)
    ]

    print("-" * 50)
    print(f"Total unique unsent stories: {len(all_stories)}")
    return all_stories
