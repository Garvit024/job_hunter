"""
Automated Free Job Hunter -> Telegram Bot
Targets: Analytics (Business/Product/Data/Growth/Strategy/BI/Decision Science),
         Senior Program Manager, Founder's Office / Chief of Staff, GTM & Strategy
Locations: Delhi NCR (Gurugram / Gurgaon / Noida / New Delhi) & Remote
Sources:
  1. LinkedIn & Naukri (via python-jobspy, posted <= 24h)
  2. We Work Remotely (public RSS feeds, <= 24h)
  3. Remote OK (public JSON API, <= 24h)
  4. X / Twitter hiring posts (optional, via twikit cookies, < 50 likes)
"""

import asyncio
import html
import json
import math
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

# Optional local .env loading (never crashes if python-dotenv isn't installed)
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

# ----------------------------
# CONFIG — tune as needed
# ----------------------------
SEARCH_TERMS = [
    "Business Analyst",
    "Product Analyst",
    "Data Analyst",
    "Senior Program Manager",
    "Founder's Office",
    "GTM Strategy",
    "Strategy Manager",
]
LOCATIONS = [
    "Gurugram, Haryana, India",
    "Delhi, India",
    "Noida, Uttar Pradesh, India",
]
HOURS_OLD = 24
MAX_LIKES_X = 50
SEEN_FILE = Path("seen_jobs.json")

INCLUDE_KEYWORDS = re.compile(
    r"\b("
    r"business analyst|product analyst|data analyst|senior analyst|"
    r"growth analyst|strategy analyst|analytics|bi analyst|decision scientist|"
    r"senior program manager|program manager|"
    r"founder'?s?\s+office|chief of staff|"
    r"gtm|go[- ]to[- ]market|"
    r"business strategy|corporate strategy|growth strategy|strategy manager|"
    r"strategy\s*(?:&|and)\s*ops|strategy\s*(?:&|and)\s*operations|"
    r"strategy lead|strategic initiatives|business operations|bizops"
    r")\b",
    re.IGNORECASE,
)
EXCLUDE_KEYWORDS = re.compile(
    r"\b(intern|internship|fresher|trainee|apprentice|sales executive|"
    r"telecaller|bpo|data entry|unpaid|google tag manager)\b",
    re.IGNORECASE,
)
EXCLUDED_COMPANIES = re.compile(
    r"\b(blinkit|eternal|zomato|policy\s*bazaar|pb\s*fintech)\b",
    re.IGNORECASE,
)
# Filters out candidate #OpenToWork posts that slip into HR/TA post searches
SEEKER_POST_KEYWORDS = re.compile(
    r"(#opentowork|\bopen to work\b|\bactively seeking\b|\bactively looking for\b|"
    r"\bseeking (?:a |an )?(?:new )?(?:opportunity|opportunities|role|position)\b|"
    r"\blooking for (?:a |an )?(?:job|opportunity|opportunities|referral|referrals|internship)\b|"
    r"\bavailable for immediate\b)",
    re.IGNORECASE,
)
HIRING_POST_KEYWORDS = re.compile(
    r"\b(we are hiring|we'?re hiring|is hiring|now hiring|urgent hiring|hiring for|"
    r"hiring a|hiring an|openings? for|looking to hire|send (?:your )?(?:cv|resume)|"
    r"share (?:your )?(?:cv|resume)|dm (?:your )?(?:cv|resume)|mail (?:your )?(?:cv|resume)|"
    r"drop your (?:cv|resume|email)|apply here|apply now)\b",
    re.IGNORECASE,
)

# Query parameters stripped during URL normalization to prevent duplicate alerts
TRACKING_QUERY_PARAMS = {
    "currentjobid",
    "ebp",
    "fbclid",
    "gclid",
    "icid",
    "pagenum",
    "position",
    "ref",
    "refid",
    "share",
    "source",
    "sr",
    "src",
    "trackingid",
    "trk",
    "trkinfo",
}

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
APIFY_API_TOKEN = os.environ.get("APIFY_API_TOKEN", "").strip()
APIFY_LINKEDIN_ACTOR = os.environ.get(
    "APIFY_LINKEDIN_ACTOR", "harvestapi~linkedin-post-search"
).strip()
APIFY_MAX_POSTS = int(os.environ.get("APIFY_MAX_POSTS", "10").strip() or "10")
X_AUTH_TOKEN = os.environ.get("X_AUTH_TOKEN", "").strip()
X_CT0 = os.environ.get("X_CT0", "").strip()


def _clean_str(value: object, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, float) and math.isnan(value):
        return default
    text = str(value).strip()
    if text.lower() == "nan" or not text:
        return default
    return text


def normalize_url(url: str) -> str:
    """Normalize a job URL by removing fragments, trailing slashes, and tracking params."""
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        parts = urllib.parse.urlsplit(raw)
        scheme = (parts.scheme or "https").lower()
        netloc = parts.netloc.lower()
        if netloc.startswith("www."):
            netloc = netloc[4:]
        path = parts.path.rstrip("/") or "/"
        query_pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=False)
        filtered = sorted(
            (k, v)
            for k, v in query_pairs
            if not k.lower().startswith("utm_")
            and k.lower() not in TRACKING_QUERY_PARAMS
        )
        query = urllib.parse.urlencode(filtered, doseq=True)
        return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))
    except Exception:
        return raw


def load_seen() -> set[str]:
    if SEEN_FILE.exists():
        try:
            data = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return set(str(item) for item in data)
        except Exception:
            return set()
    return set()


def save_seen(seen: set[str]) -> None:
    # Keep last 2,000 IDs so file stays tiny
    recent = sorted(seen)[-2000:]
    SEEN_FILE.write_text(json.dumps(recent, indent=2), encoding="utf-8")


def is_excluded_company(company: str, title: str = "", url: str = "") -> bool:
    haystack = " ".join(part for part in (company, title, url) if part)
    return bool(EXCLUDED_COMPANIES.search(haystack))


def matches_profile(title: str, company: str = "", url: str = "") -> bool:
    if not title:
        return False
    if is_excluded_company(company, title, url):
        return False
    return bool(INCLUDE_KEYWORDS.search(title)) and not bool(
        EXCLUDE_KEYWORDS.search(title)
    )


def fetch_jobspy_jobs() -> list[dict]:
    results = []
    try:
        from jobspy import scrape_jobs
    except ImportError:
        print("[jobspy] python-jobspy not installed; skipping LinkedIn/Naukri.")
        return results

    for term in SEARCH_TERMS:
        for loc in LOCATIONS:
            try:
                df = scrape_jobs(
                    site_name=["linkedin", "naukri"],
                    search_term=term,
                    location=loc,
                    results_wanted=15,
                    hours_old=HOURS_OLD,
                    country_indeed="India",
                    linkedin_fetch_description=False,
                )
                if df is None or df.empty:
                    continue
                for _, row in df.iterrows():
                    title = _clean_str(row.get("title"))
                    raw_url = _clean_str(row.get("job_url"))
                    company = _clean_str(row.get("company"), default="Unknown")
                    norm_url = normalize_url(raw_url)
                    if not norm_url or not matches_profile(title, company, norm_url):
                        continue
                    location = _clean_str(row.get("location"), default=loc)
                    site = _clean_str(row.get("site"), default="jobspy").title()
                    results.append(
                        {
                            "id": f"jobspy:{norm_url}",
                            "norm_url": norm_url,
                            "title": title,
                            "company": company,
                            "location": location,
                            "source": site,
                            "url": raw_url,
                            "meta": "Posted ≤ 24h",
                        }
                    )
            except Exception as e:
                print(f"[jobspy] Error for {term!r} in {loc!r}: {e}")
            time.sleep(1.5)
    return results


def fetch_wwr_jobs() -> list[dict]:
    results = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=HOURS_OLD)
    feeds = [
        "https://weworkremotely.com/remote-jobs.rss",
        "https://weworkremotely.com/categories/remote-product-jobs.rss",
    ]
    for feed_url in feeds:
        try:
            req = urllib.request.Request(
                feed_url, headers={"User-Agent": "JobHunterBot/1.0"}
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = resp.read()
            root = ET.fromstring(data)
            for item in root.findall("./channel/item"):
                raw_title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                pub_raw = (item.findtext("pubDate") or "").strip()
                norm_url = normalize_url(link)
                if not norm_url:
                    continue
                company, role = (
                    [p.strip() for p in raw_title.split(":", 1)]
                    if ":" in raw_title
                    else ("Remote Company", raw_title)
                )
                if not matches_profile(role, company, norm_url):
                    continue
                try:
                    pub_dt = parsedate_to_datetime(pub_raw)
                    if pub_dt.tzinfo is None:
                        pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                    if pub_dt < cutoff:
                        continue
                except Exception:
                    pass
                results.append(
                    {
                        "id": f"wwr:{norm_url}",
                        "norm_url": norm_url,
                        "title": role,
                        "company": company,
                        "location": "Remote",
                        "source": "We Work Remotely",
                        "url": link,
                        "meta": "Posted ≤ 24h",
                    }
                )
        except Exception as e:
            print(f"[WWR] Error reading {feed_url}: {e}")
    return results


def fetch_remoteok_jobs() -> list[dict]:
    results = []
    cutoff_ts = time.time() - (HOURS_OLD * 3600)
    try:
        req = urllib.request.Request(
            "https://remoteok.com/api",
            headers={"User-Agent": "JobHunterBot/1.0"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        for job in payload:
            if not isinstance(job, dict) or "position" not in job:
                continue
            title = _clean_str(job.get("position"))
            raw_url = _clean_str(job.get("url"))
            if raw_url.startswith("/"):
                raw_url = f"https://remoteok.com{raw_url}"
            norm_url = normalize_url(raw_url)
            company = _clean_str(job.get("company"), default="Unknown")
            epoch = job.get("epoch") or 0
            if not norm_url or not matches_profile(title, company, norm_url):
                continue
            if epoch and float(epoch) < cutoff_ts:
                continue
            location = _clean_str(job.get("location"), default="Remote")
            results.append(
                {
                    "id": f"remoteok:{norm_url}",
                    "norm_url": norm_url,
                    "title": title,
                    "company": company,
                    "location": location,
                    "source": "Remote OK",
                    "url": raw_url,
                    "meta": "Posted ≤ 24h",
                }
            )
    except Exception as e:
        print(f"[RemoteOK] Error: {e}")
    return results


async def fetch_x_posts_async() -> list[dict]:
    if not (X_AUTH_TOKEN and X_CT0):
        print("[X] X_AUTH_TOKEN / X_CT0 not set; skipping X posts.")
        return []
    try:
        from twikit import Client
    except ImportError:
        print("[X] twikit not installed; skipping X posts.")
        return []

    results = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=HOURS_OLD)
    client = Client("en-US")
    client.set_cookies({"auth_token": X_AUTH_TOKEN, "ct0": X_CT0})

    queries = [
        '("hiring" OR "we\'re hiring") ("business analyst" OR "product analyst" OR "data analyst") ("delhi" OR "gurgaon" OR "gurugram" OR "noida" OR "remote") -filter:replies',
        '("hiring" OR "we\'re hiring") ("founder\'s office" OR "founders office" OR "chief of staff" OR "program manager" OR "gtm" OR "strategy") ("delhi" OR "gurgaon" OR "gurugram" OR "noida" OR "remote") -filter:replies',
    ]
    for q in queries:
        try:
            tweets = await client.search_tweet(q, "Latest", count=20)
            for t in tweets:
                likes = getattr(t, "favorite_count", 0) or 0
                if likes >= MAX_LIKES_X:
                    continue
                created_raw = getattr(t, "created_at", "")
                try:
                    created_dt = parsedate_to_datetime(created_raw)
                    if created_dt.tzinfo is None:
                        created_dt = created_dt.replace(tzinfo=timezone.utc)
                    if created_dt < cutoff:
                        continue
                except Exception:
                    pass
                text = (getattr(t, "text", "") or "").replace("\n", " ").strip()
                user = getattr(t, "user", None)
                handle = getattr(user, "screen_name", "x") if user else "x"
                url = f"https://x.com/{handle}/status/{t.id}"
                if is_excluded_company(handle, text, url) or EXCLUDE_KEYWORDS.search(
                    text
                ):
                    continue
                snippet = text[:160] + ("..." if len(text) > 160 else "")
                results.append(
                    {
                        "id": f"x:{t.id}",
                        "norm_url": normalize_url(url),
                        "title": snippet,
                        "company": f"@{handle}",
                        "location": "Delhi NCR / Remote",
                        "source": "X (Twitter)",
                        "url": url,
                        "meta": f"{likes} likes · ≤ 24h",
                    }
                )
        except Exception as e:
            print(f"[X] Error querying {q}: {e}")
    return results


def send_telegram_message(text: str) -> None:
    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        print("Telegram credentials missing; printing digest instead:\n")
        print(text)
        return

    api_url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = urllib.parse.urlencode(
        {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        }
    ).encode("utf-8")
    req = urllib.request.Request(api_url, data=payload, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        if resp.status != 200:
            raise RuntimeError(f"Telegram API returned {resp.status}")


def format_and_send(jobs: list[dict]) -> None:
    if not jobs:
        print("No new matching jobs found.")
        return

    header = (
        f"<b>New Target Jobs ({len(jobs)})</b>\n"
        f"<i>Analytics, PM, Founder's Office, GTM &amp; Strategy · Delhi NCR &amp; Remote · Last 24h</i>\n\n"
    )
    chunks = []
    current = header

    for i, job in enumerate(jobs, start=1):
        title = html.escape(job["title"])
        company = html.escape(job["company"])
        location = html.escape(job["location"])
        source = html.escape(job["source"])
        meta = html.escape(job["meta"])
        url = html.escape(job["url"], quote=True)
        entry = (
            f"{i}. <b><a href=\"{url}\">{title}</a></b>\n"
            f"   {company} · {location}\n"
            f"   <i>{source} ({meta})</i>\n\n"
        )
        if len(current) + len(entry) > 3800:
            chunks.append(current)
            current = entry
        else:
            current += entry

    if current.strip():
        chunks.append(current)

    for chunk in chunks:
        send_telegram_message(chunk)
        time.sleep(0.5)


def deduplicate_jobs(jobs: list[dict], seen: set[str]) -> list[dict]:
    """Filter out jobs already in `seen` or duplicated by ID/normalized URL."""
    new_jobs = []
    seen_urls = {
        entry.split(":", 1)[1]
        for entry in seen
        if ":" in entry and entry.split(":", 1)[1].startswith("http")
    }
    for job in jobs:
        job_id = job["id"]
        norm_url = job.get("norm_url") or normalize_url(job.get("url", ""))
        if job_id in seen or (norm_url and norm_url in seen_urls):
            continue
        seen.add(job_id)
        if norm_url:
            seen_urls.add(norm_url)
        new_jobs.append(job)
    return new_jobs


def fetch_linkedin_posts_apify() -> list[dict]:
    """Fetch recent LinkedIn HR/TA hiring posts via Apify (no LinkedIn cookies required)."""
    if not APIFY_API_TOKEN:
        print("[Apify] APIFY_API_TOKEN not set; skipping LinkedIn posts.")
        return []

    results = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=HOURS_OLD)
    # Use "we are hiring" / "hiring for" to avoid burning Apify credits on #OpenToWork posts.
    # Each query stays <= 5 OR operators; 3 x 10 posts x 2 runs/day ~= $3.60/mo (within $5 free tier).
    queries = [
        '("we are hiring" OR "hiring for") ("business analyst" OR "data analyst" OR "product analyst") (gurugram OR noida OR delhi)',
        '("we are hiring" OR "hiring for") ("founder\'s office" OR "chief of staff" OR "program manager") (gurugram OR noida OR delhi)',
        '("we are hiring" OR "hiring for") (gtm OR "go to market" OR strategy) (gurugram OR noida OR delhi)',
    ]
    actor_id = APIFY_LINKEDIN_ACTOR.replace("/", "~")
    endpoint = f"https://api.apify.com/v2/acts/{urllib.parse.quote(actor_id, safe='~')}/run-sync-get-dataset-items"
    body = json.dumps(
        {
            "searchQueries": queries,
            "postedLimit": "24h" if HOURS_OLD <= 24 else "week",
            "sortBy": "date",
            "maxPosts": APIFY_MAX_POSTS,
            "profileScraperMode": "short",
            "scrapeReactions": False,
            "scrapeComments": False,
        }
    ).encode("utf-8")

    try:
        req = urllib.request.Request(
            endpoint,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {APIFY_API_TOKEN}",
                "User-Agent": "JobHunterBot/1.0",
            },
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        items = (
            payload
            if isinstance(payload, list)
            else payload.get("elements", [])
            if isinstance(payload, dict)
            else []
        )
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_url = _clean_str(
                item.get("linkedinUrl") or item.get("postUrl") or item.get("url")
            )
            norm_url = normalize_url(raw_url)
            text = (
                _clean_str(item.get("content") or item.get("text"))
                .replace("\n", " ")
                .strip()
            )
            if not norm_url or not text:
                continue

            author_obj = item.get("author")
            if isinstance(author_obj, dict):
                author = _clean_str(author_obj.get("name"), default="LinkedIn Author")
            else:
                author = _clean_str(item.get("authorName"), default="LinkedIn Author")

            if (
                is_excluded_company(author, text, norm_url)
                or EXCLUDE_KEYWORDS.search(text)
                or SEEKER_POST_KEYWORDS.search(text)
                or not HIRING_POST_KEYWORDS.search(text)
            ):
                continue
            if not (
                INCLUDE_KEYWORDS.search(text)
                or re.search(r"\bstrategy\b", text, re.IGNORECASE)
            ):
                continue

            # Optional freshness check when structured timestamp is returned
            posted_at = item.get("postedAt")
            posted_dt = None
            if isinstance(posted_at, dict):
                ts_ms = posted_at.get("timestamp")
                date_str = posted_at.get("date")
                if isinstance(ts_ms, (int, float)) and ts_ms > 0:
                    posted_dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
                elif isinstance(date_str, str) and date_str.strip():
                    try:
                        posted_dt = datetime.fromisoformat(
                            date_str.replace("Z", "+00:00")
                        )
                    except ValueError:
                        pass
            elif isinstance(item.get("publishedAt"), str):
                try:
                    posted_dt = datetime.fromisoformat(
                        item["publishedAt"].replace("Z", "+00:00")
                    )
                except ValueError:
                    pass
            if posted_dt is not None:
                if posted_dt.tzinfo is None:
                    posted_dt = posted_dt.replace(tzinfo=timezone.utc)
                if posted_dt < cutoff:
                    continue

            engagement = item.get("engagement")
            likes = None
            if isinstance(engagement, dict) and engagement.get("likes") is not None:
                likes = engagement.get("likes")
            elif item.get("reactionsCount") is not None:
                likes = item.get("reactionsCount")

            snippet = text[:160] + ("..." if len(text) > 160 else "")
            meta = f"{likes} likes · ≤ 24h" if likes is not None else "Posted ≤ 24h"
            results.append(
                {
                    "id": f"li_post:{norm_url}",
                    "norm_url": norm_url,
                    "title": snippet,
                    "company": author,
                    "location": "Delhi NCR / Remote",
                    "source": "LinkedIn Posts (Apify)",
                    "url": raw_url,
                    "meta": meta,
                }
            )
    except Exception as e:
        print(f"[Apify] Error fetching LinkedIn posts: {e}")
    return results


def main() -> None:
    dry_run = not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID)
    seen = load_seen()

    jobspy_jobs = fetch_jobspy_jobs()
    li_posts = fetch_linkedin_posts_apify()
    wwr_jobs = fetch_wwr_jobs()
    remoteok_jobs = fetch_remoteok_jobs()
    x_jobs = asyncio.run(fetch_x_posts_async())

    all_jobs = []
    all_jobs.extend(jobspy_jobs)
    all_jobs.extend(li_posts)
    all_jobs.extend(wwr_jobs)
    all_jobs.extend(remoteok_jobs)
    all_jobs.extend(x_jobs)

    # Deduplicate on a copy during dry run so we don't mutate seen_jobs.json
    working_seen = set(seen)
    new_jobs = deduplicate_jobs(all_jobs, working_seen)

    raw_counts = Counter(job["source"] for job in all_jobs)
    new_counts = Counter(job["source"] for job in new_jobs)
    print(f"Scanned {len(all_jobs)} jobs | {len(new_jobs)} new.")
    if raw_counts:
        print("Breakdown by source (matched -> new):")
        for source, count in sorted(raw_counts.items()):
            print(f"  - {source}: {count} -> {new_counts.get(source, 0)}")

    format_and_send(new_jobs)

    if dry_run:
        print("[DRY RUN] Telegram credentials not set; seen_jobs.json was not modified.")
    else:
        save_seen(working_seen)


if __name__ == "__main__":
    main()
