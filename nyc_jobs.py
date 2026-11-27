#!/usr/bin/env python3
"""
Collect job postings from NYC Web3 / AI / Healthtech companies into a CSV.

Sources: public job-board APIs of Greenhouse, Lever and Ashby (no scraping, no API keys).
Every company has exactly ONE (platform, board name) pair, plus a word that must appear in its
postings. Guessing across platforms was removed on purpose: the same board name can belong to a
different company on another platform (e.g. "circle" on Ashby is not Circle/USDC).

Default result: remote developer jobs at companies based in New York City, open to the whole
world, to Europe/EMEA, or to the US only (see the remote_scope column).

Usage:
    python3 nyc_jobs.py                          # remote: Worldwide + Europe/EMEA + US only -> jobs.csv
    python3 nyc_jobs.py --scope worldwide        # only roles open to any country
    python3 nyc_jobs.py --scope europe           # Worldwide + Europe/EMEA
    python3 nyc_jobs.py --scope any              # everything, incl. office, other regions, unclear
    python3 nyc_jobs.py --include-likely         # also companies only "likely" in NYC (see nyc_hq column)
    python3 nyc_jobs.py --max-age-days 30        # HN / aggregator posts not older than 30 days
    python3 nyc_jobs.py --check                  # only test company boards, show NYC status
    python3 nyc_jobs.py --no-hn --no-aggregators # only the curated company list
    python3 nyc_jobs.py --companies my.json      # your own company list (see COMPANIES format)
    python3 nyc_jobs.py --out result.csv
    python3 nyc_jobs.py --events                 # + upcoming NYC events from Luma -> events.csv

Requires Python 3.8+, standard library only.
"""

import argparse
import csv
import html
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Companies headquartered in New York City.
# (name, niche, platform, board name, word that must appear in the postings)
# platform: "greenhouse" | "lever" | "ashby"
# Board name = the part of the job-board URL: job-boards.greenhouse.io/<name>,
# jobs.lever.co/<name>, jobs.ashbyhq.com/<name>.
#
# Checked on 2026-11-26:
#   [API]  the board's public API answered with this company's jobs
#   [URL]  the company's live job pages use this board; the API was not confirmed
# ---------------------------------------------------------------------------
COMPANIES = [
    # --- Web3 / crypto ---
    ("Gemini",          "Web3",       "greenhouse", "gemini",                "Gemini"),      # [API]
    ("Galaxy",          "Web3",       "greenhouse", "galaxydigitalservices", "Galaxy"),      # [API]
    ("Fireblocks",      "Web3",       "greenhouse", "fireblocks",            "Fireblocks"),  # [API]
    ("Uniswap Labs",    "Web3",       "ashby",      "uniswap",               "Uniswap"),     # [API]
    # --- AI ---
    ("Clay",            "AI",         "ashby",      "claylabs",              "Clay"),        # [API]
    ("Rogo",            "AI",         "ashby",      "rogo",                  "Rogo"),        # [API]
    ("Ramp",            "AI",         "ashby",      "ramp",                  "Ramp"),        # [API] fintech, AI-heavy
    ("Datadog",         "AI",         "greenhouse", "datadog",               "Datadog"),     # [API] observability + AI
    # --- Healthtech ---
    ("Zocdoc",          "Healthcare", "greenhouse", "zocdoc",                "Zocdoc"),      # [API]
    ("Oscar Health",    "Healthcare", "greenhouse", "oscar",                 "Oscar"),       # [API]
    ("Flatiron Health", "Healthcare", "greenhouse", "flatironhealth",        "Flatiron"),    # [API]
    ("Tennr",           "Healthcare", "ashby",      "tennr",                 "Tennr"),       # [API]
    ("Talkiatry",       "Healthcare", "ashby",      "talkiatry",             "Talkiatry"),   # [API]
]
# Removed: Paxos, Runway (their public job-board API answers "not found"), Hebbia (on-site only).
# NYC companies worth adding once you know their board (open their Careers page, click any
# job and copy the name from the URL): Circle (USDC), Chainalysis, Cedar, Headway, Spring Health.
# Not NYC-headquartered, so left out: Coinbase, Alchemy, Chainlink, Consensys, MoonPay, Anchorage.

USER_AGENT = "Mozilla/5.0 (job-search script; personal use)"
REQUEST_DELAY = 0.4  # seconds between requests, be polite

# ---------------------------------------------------------------------------
# Keyword rules
# ---------------------------------------------------------------------------
NICHE_PATTERNS = {
    "Web3": r"\b(web3|blockchain|crypto\w*|defi|smart contracts?|solidity|stablecoins?|nfts?|on-?chain|"
            r"ethereum|solana|evm|tokeni[sz]ation|wallets?|usdc|layer ?2|l2s?)\b",
    "AI": r"\b(ai|a\.i\.|llms?|genai|generative|machine learning|ml|deep learning|nlp|agents?|agentic|"
          r"ai-native|rag|openai|anthropic|claude|gpt|langchain|embeddings?|inference)\b",
    "Healthcare": r"\b(health\w*|healthcare|clinical|clinicians?|patients?|hipaa|medical|medicine|"
                  r"providers?|care|telehealth|pharma\w*|ehr|payers?|therapy|behavioral)\b",
}
# Minimum keyword hits in the description for a niche to be added on top of the company's default niche
NICHE_MIN_HITS = 3

ENGINEERING_TITLE = re.compile(
    r"\b(engineer\w*|developer|software|full[\s-]?stack|front[\s-]?end|back[\s-]?end|swe|"
    r"devops|sre|architect|programmer|ml|ai|tech lead|cto)\b", re.I)

WORLDWIDE = re.compile(
    r"\b(worldwide|anywhere|global(ly)?[\s-]+remote|remote[\s,(/-]+global|work from anywhere|"
    r"any location|fully distributed|all time ?zones|location[\s-]agnostic|international)\b", re.I)
EUROPE = re.compile(
    r"\b(emea|europe|european|eu\b|e\.u\.|spain|españa|madrid|barcelona|portugal|lisbon|uk\b|"
    r"united kingdom|london|germany|berlin|france|paris|netherlands|amsterdam|poland|ireland|"
    r"dublin|cet\b|cest\b|gmt)\b", re.I)
US_LOC = re.compile(
    r"\b(united states|usa|u\.s\.a?\.?|us\b|us-|new york|nyc|ny\b|san francisco|sf\b|california|"
    r"texas|chicago|boston|seattle|austin|denver|miami|north america|americas|"
    r"[A-Za-z .]+,\s?(ny|ca|tx|ma|wa|il|co|fl|ga|nj|pa|or|nc|va|dc))\b", re.I)
US_ONLY_TEXT = re.compile(
    r"(authori[sz]ed to work in the (united states|u\.?s\.?)|"
    r"(must|need to|required to) (be )?(reside|located|based|live) in the (united states|u\.?s\.?)|"
    r"\bus[\s-]based\b|based in the (united states|u\.?s\.?)|within the (united states|u\.?s\.?)|"
    r"remote[\s,(-]+(us|usa|united states)\b|u\.?s\.? work authori[sz]ation|"
    r"unable to sponsor|do not (offer|provide) (visa )?sponsorship)", re.I)
REMOTE_WORD = re.compile(r"\bremote\b", re.I)
HYBRID_WORD = re.compile(r"\bhybrid\b", re.I)


# ---------------------------------------------------------------------------
# HTTP + platform adapters. Each adapter returns a list of normalized dicts:
# title, location, department, url, posted, description, workplace (Remote/Hybrid/OnSite/""), source
# ---------------------------------------------------------------------------
def fetch_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code in (404, 400):
            return None
        raise
    finally:
        time.sleep(REQUEST_DELAY)


def strip_html(s):
    s = html.unescape(s or "")
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def from_greenhouse(slug):
    data = fetch_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
    if not data or "jobs" not in data:
        return None
    out = []
    for j in data["jobs"]:
        loc = (j.get("location") or {}).get("name", "")
        offices = ", ".join(o.get("name", "") for o in j.get("offices") or [])
        out.append({
            "title": j.get("title", ""),
            "location": loc if loc else offices,
            "department": ", ".join(d.get("name", "") for d in j.get("departments") or []),
            "url": j.get("absolute_url", ""),
            "posted": (j.get("updated_at") or "")[:10],
            "description": strip_html(j.get("content", "")),
            "workplace": "",
            "source": "Greenhouse",
        })
    return out


def from_lever(slug):
    data = fetch_json(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    if not isinstance(data, list):
        return None
    out = []
    for j in data:
        cat = j.get("categories") or {}
        all_locs = cat.get("allLocations") or []
        loc = cat.get("location", "")
        if all_locs:
            loc = "; ".join(dict.fromkeys([loc] + all_locs)) if loc else "; ".join(all_locs)
        created = j.get("createdAt")
        posted = datetime.fromtimestamp(created / 1000, tz=timezone.utc).strftime("%Y-%m-%d") if created else ""
        desc = " ".join([j.get("descriptionPlain", ""), j.get("additionalPlain", "")] +
                        [strip_html(l.get("content", "")) for l in j.get("lists") or []])
        wp = (j.get("workplaceType") or "").lower()
        out.append({
            "title": j.get("text", ""),
            "location": loc,
            "department": cat.get("team", "") or cat.get("department", ""),
            "url": j.get("hostedUrl", ""),
            "posted": posted,
            "description": desc,
            "workplace": {"remote": "Remote", "hybrid": "Hybrid", "onsite": "OnSite", "on-site": "OnSite"}.get(wp, ""),
            "source": "Lever",
        })
    return out


def from_ashby(slug):
    data = fetch_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true")
    if not data or "jobs" not in data:
        return None
    out = []
    for j in data["jobs"]:
        if j.get("isListed") is False:
            continue
        locs = [j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        wp = (j.get("workplaceType") or "").lower()
        workplace = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "OnSite"}.get(wp, "")
        if not workplace and j.get("isRemote"):
            workplace = "Remote"
        out.append({
            "title": j.get("title", ""),
            "location": "; ".join(dict.fromkeys(l for l in locs if l)),
            "department": j.get("department", "") or j.get("team", ""),
            "url": j.get("jobUrl", ""),
            "posted": (j.get("publishedAt") or "")[:10],
            "description": j.get("descriptionPlain", "") or strip_html(j.get("descriptionHtml", "")),
            "workplace": workplace,
            "source": "Ashby",
        })
    return out


def from_workable(slug):
    data = fetch_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true")
    if not data or "jobs" not in data:
        return None
    out = []
    for j in data["jobs"]:
        locs = j.get("locations") or [{"city": j.get("city"), "region": j.get("state"), "country": j.get("country")}]
        loc = "; ".join(", ".join(x for x in (l.get("city"), l.get("region"), l.get("country")) if x) for l in locs)
        out.append({
            "title": j.get("title", ""),
            "location": ("Remote; " + loc) if j.get("telecommuting") else loc,
            "department": j.get("department", "") or "",
            "url": j.get("url", "") or j.get("shortlink", ""),
            "posted": (j.get("published_on") or j.get("created_at") or "")[:10],
            "description": strip_html(j.get("description", "")),
            "workplace": "Remote" if j.get("telecommuting") else "",
            "source": "Workable",
        })
    return out


def from_smartrecruiters(slug):
    data = fetch_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100")
    if not data or "content" not in data:
        return None
    out = []
    for j in data["content"]:
        l = j.get("location") or {}
        loc = l.get("fullLocation") or ", ".join(x for x in (l.get("city"), l.get("region"), l.get("country")) if x)
        out.append({
            "title": j.get("name", ""),
            "location": ("Remote; " + loc) if l.get("remote") else loc,
            "department": (j.get("department") or {}).get("label", ""),
            "url": f"https://jobs.smartrecruiters.com/{slug}/{j.get('id', '')}",
            "posted": (j.get("releasedDate") or "")[:10],
            "description": "",  # the list endpoint has no description
            "workplace": "Remote" if l.get("remote") else "",
            "source": "SmartRecruiters",
        })
    return out


def from_recruitee(slug):
    data = fetch_json(f"https://{slug}.recruitee.com/api/offers/")
    if not data or "offers" not in data:
        return None
    out = []
    for j in data["offers"]:
        loc = j.get("location") or ", ".join(x for x in (j.get("city"), j.get("country")) if x)
        out.append({
            "title": j.get("title", ""),
            "location": ("Remote; " + loc) if j.get("remote") else loc,
            "department": j.get("department", "") or "",
            "url": j.get("careers_url", ""),
            "posted": (j.get("published_at") or "")[:10],
            "description": strip_html((j.get("description") or "") + " " + (j.get("requirements") or "")),
            "workplace": "Remote" if j.get("remote") else ("Hybrid" if j.get("hybrid") else ""),
            "source": "Recruitee",
        })
    return out


ADAPTERS = {"greenhouse": from_greenhouse, "lever": from_lever, "ashby": from_ashby,
            "workable": from_workable, "smartrecruiters": from_smartrecruiters, "recruitee": from_recruitee}


def fetch_company(platform, board, must_mention):
    """Returns (jobs, status). status: 'ok' | 'not found' | 'empty' | 'wrong company?' | 'error: ...'"""
    try:
        jobs = ADAPTERS[platform](board)
    except Exception as e:
        return [], f"error: {e}"
    if jobs is None:
        return [], "not found"
    if not jobs:
        return [], "empty"
    blob = " ".join(j["title"] + " " + j["url"] + " " + j["description"][:3000] for j in jobs)
    if must_mention and must_mention.lower() not in blob.lower():
        return [], "wrong company?"
    return jobs, "ok"


# ---------------------------------------------------------------------------
# Free sources, no API key:
#   Hacker News "Ask HN: Who is hiring?" (via the Algolia HN API)  -> NYC companies + their posts
#   RemoteOK, Himalayas, Jobicy (public JSON feeds of remote jobs)  -> remote jobs, matched to NYC companies
# RemoteOK and Jobicy ask that you credit them and link to the original posting: the CSV keeps
# their job URL in the "url" column. Fine for personal use; don't republish the CSV as your own job board.
# ---------------------------------------------------------------------------
NYC_TEXT = re.compile(r"\b(nyc|new york|brooklyn|manhattan|queens)\b", re.I)
ATS_LINK = re.compile(
    r"(?:boards|job-boards)\.greenhouse\.io/(?:embed/job_board\?for=)?(?P<greenhouse>[A-Za-z0-9_-]+)"
    r"|jobs\.lever\.co/(?P<lever>[A-Za-z0-9_.-]+)"
    r"|jobs\.ashbyhq\.com/(?P<ashby>[A-Za-z0-9_.%-]+)"
    r"|apply\.workable\.com/(?P<workable>[A-Za-z0-9_-]+)"
    r"|(?:jobs|careers)\.smartrecruiters\.com/(?P<smartrecruiters>[A-Za-z0-9_-]+)"
    r"|(?P<recruitee>[A-Za-z0-9-]+)\.recruitee\.com", re.I)
ATS_SKIP = {"embed", "jobs", "job_app", "api", "j", "www", "careers", "oneclick-ui"}


def norm_company(name):
    n = re.sub(r"[^a-z0-9 ]", "", (name or "").lower())
    n = re.sub(r"\b(inc|llc|ltd|corp|co|labs|hq|technologies|technology|the)\b", "", n)
    return re.sub(r"\s+", "", n)


def hn_who_is_hiring(months):
    """Returns (posts, boards). posts: NYC job posts as job dicts; boards: {(platform, slug): company}."""
    data = fetch_json("https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=20")
    stories = [h for h in (data or {}).get("hits", [])
               if (h.get("title") or "").lower().startswith("ask hn: who is hiring")][:months]
    posts, boards = [], {}
    for s in stories:
        thread = fetch_json(f"https://hn.algolia.com/api/v1/items/{s['objectID']}") or {}
        print(f"  HN: {s['title']} — {len(thread.get('children') or [])} posts")
        for c in thread.get("children") or []:
            raw = html.unescape(c.get("text") or "")
            if not raw:
                continue
            header = strip_html(re.split(r"<p>", raw, maxsplit=1)[0])
            if not NYC_TEXT.search(header):  # NYC must be in the header line (the post's location)
                continue
            company = header.split("|")[0]
            company = re.sub(r"https?://\S+|www\.\S+", "", company)      # drop URLs
            company = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", company)     # drop "(...)" and "[...]"
            company = re.sub(r"\s+", " ", company).strip(" -–—,:")[:80]
            for m in ATS_LINK.finditer(raw):
                platform, slug = next((k, v) for k, v in m.groupdict().items() if v)
                slug = slug.strip(".")
                if slug.lower() not in ATS_SKIP:
                    boards[(platform, slug)] = company
            posts.append({
                "company": company,
                "title": header[:200],
                "location": header,
                "department": "",
                "url": f"https://news.ycombinator.com/item?id={c['id']}",
                "posted": (c.get("created_at") or "")[:10],
                "description": strip_html(raw),
                "workplace": "Remote" if REMOTE_WORD.search(header) else "",
                "source": "HN Who is hiring",
            })
    return posts, boards


def from_remoteok():
    data = fetch_json("https://remoteok.com/api") or []
    out = []
    for j in data[1:]:  # first element is the legal notice
        out.append({
            "company": j.get("company", ""),
            "title": j.get("position", ""),
            "location": j.get("location", ""),
            "department": ", ".join(j.get("tags") or []),
            "url": j.get("url", ""),
            "posted": (j.get("date") or "")[:10],
            "description": strip_html(j.get("description", "")),
            "workplace": "Remote",
            "source": "RemoteOK",
        })
    return out


def from_himalayas(pages):
    out, cursor = [], None
    for _ in range(pages):
        url = "https://himalayas.app/jobs/api?limit=20" + (f"&cursor={cursor}" if cursor else "")
        data = fetch_json(url) or {}
        for j in data.get("jobs") or []:
            locs = j.get("locationRestrictions") or []
            pub = j.get("pubDate")
            out.append({
                "company": j.get("companyName", ""),
                "title": j.get("title", ""),
                "location": ", ".join(locs) if locs else "Worldwide",
                "department": ", ".join(j.get("categories") or []),
                "url": j.get("applicationLink", "") or j.get("guid", ""),
                "posted": datetime.fromtimestamp(pub, tz=timezone.utc).strftime("%Y-%m-%d") if isinstance(pub, (int, float)) else "",
                "description": strip_html(j.get("description", "") or j.get("excerpt", "")),
                "workplace": "Remote",
                "source": "Himalayas",
                "expires": (datetime.fromtimestamp(j["expiryDate"], tz=timezone.utc)
                            if isinstance(j.get("expiryDate"), (int, float)) else None),
            })
        cursor = data.get("nextCursor")
        if not cursor:
            break
    return out


def from_jobicy():
    out, seen = [], set()
    for tag in ("web3", "blockchain", "crypto", "ai", "llm", "machine learning", "healthcare", "health"):
        data = fetch_json("https://jobicy.com/api/v2/remote-jobs?count=50&tag=" + urllib.request.quote(tag)) or {}
        for j in data.get("jobs") or []:
            if j.get("id") in seen:
                continue
            seen.add(j.get("id"))
            geo = (j.get("jobGeo") or "").strip()
            out.append({
                "company": j.get("companyName", ""),
                "title": j.get("jobTitle", ""),
                "location": "Worldwide" if geo.lower() == "anywhere" else geo,
                "department": ", ".join(j.get("jobIndustry") or []),
                "url": j.get("url", ""),
                "posted": (j.get("pubDate") or "")[:10],
                "description": strip_html(j.get("jobDescription", "")),
                "workplace": "Remote",
                "source": "Jobicy",
            })
    return out


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------
def classify_niches(job, default_niche, min_hits=NICHE_MIN_HITS):
    niches = [x for x in (default_niche or "").split("; ") if x]
    title_dept = f"{job['title']} {job['department']}"
    for niche, pattern in NICHE_PATTERNS.items():
        if niche in niches:
            continue
        if re.search(pattern, title_dept, re.I):
            niches.append(niche)
        elif len(re.findall(pattern, job["description"], re.I)) >= min_hits:
            niches.append(niche)
    return "; ".join(niches)


def classify_remote(job):
    """Returns (work_format, remote_scope, evidence)."""
    loc = job["location"] or ""
    desc = job["description"] or ""
    wp = job["workplace"]

    is_remote = wp == "Remote" or bool(REMOTE_WORD.search(loc))
    is_hybrid = wp == "Hybrid" or bool(HYBRID_WORD.search(loc))
    fmt = "Remote"
    if not is_remote:
        # some boards put the office in location but the description says remote-friendly
        if re.search(r"\b(fully remote|remote[- ]first|100% remote|remote position|this role is remote)\b", desc, re.I):
            fmt = "Remote (per description)"
        else:
            return ("Hybrid" if is_hybrid else "On-site"), "N/A (office)", loc
    # 1) location field is the strongest signal
    if WORLDWIDE.search(loc):
        return fmt, "Worldwide", loc
    if EUROPE.search(loc):
        scope = "Europe/EMEA"
        if US_LOC.search(loc):
            scope = "US + Europe"
        return fmt, scope, loc
    # a specific non-US, non-European place (e.g. "Remote - Canada", "LATAM")
    loc_rest = re.sub(r"\b(remote|hybrid|full[\s-]?time|contract)\b", "", loc, flags=re.I).strip(" ,;|/()-–")
    if loc_rest and not US_LOC.search(loc):
        return fmt, "Other region", loc
    # 2) description
    m_ww = WORLDWIDE.search(desc)
    m_eu = re.search(r"\b(emea|europe|european time ?zones?|cet|spain)\b", desc, re.I)
    m_us = US_ONLY_TEXT.search(desc)
    if US_LOC.search(loc) or m_us:
        if m_ww and not m_us:
            return fmt, "Worldwide (per description, check)", m_ww.group(0)
        return fmt, "US only", (m_us.group(0) if m_us else loc)
    if m_eu:  # "anywhere in EMEA" is Europe, not worldwide
        return fmt, "Europe/EMEA (per description, check)", m_eu.group(0)
    if m_ww:
        return fmt, "Worldwide (per description, check)", m_ww.group(0)
    return fmt, "Unclear, check posting", loc


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# --events: upcoming events in New York from public iCal (.ics) feeds
# Luma: open https://luma.com/nyc (or a community calendar on Luma), click "Add iCal Subscription",
# copy the link and paste it into EVENT_FEEDS below, or pass it with --events-ics "<link>".
# Any other .ics feed works too (Meetup group feeds, a company's own Luma calendar, ...).
# ---------------------------------------------------------------------------
EVENT_FEEDS = [
    "https://api.luma.com/ics/get?entity=discover&id=discplace-Izx1rQVSh8njYpP",  # Luma: all New York events
    # add more feeds here, e.g. a crypto community calendar on Luma ("Add iCal Subscription" on its page)
]
EVENT_FIELDS = ["date_ny", "event", "venue", "url", "hiring_companies", "niche", "organizer", "feed"]
NYC_VENUE = re.compile(r"\b(new york|nyc|brooklyn|manhattan|queens|bronx|staten island|"
                       r"ny\s*1[01]\d{3}|,\s*ny\b)", re.I)


def fetch_text(url):
    req = urllib.request.Request(url.replace("webcal://", "https://"), headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


def ics_unescape(v):
    return v.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def ics_time(value, params):
    """ICS DTSTART -> aware datetime (UTC 'Z', TZID=..., floating, or all-day date)."""
    tzname = re.search(r"TZID=([^;:]+)", params)
    value = value.strip()
    try:
        if len(value) == 8:  # all-day
            dt = datetime.strptime(value, "%Y%m%d")
        else:
            dt = datetime.strptime(value.rstrip("Z")[:15], "%Y%m%dT%H%M%S")
    except ValueError:
        return None
    if value.endswith("Z"):
        return dt.replace(tzinfo=timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        return dt.replace(tzinfo=ZoneInfo(tzname.group(1) if tzname else "America/New_York"))
    except Exception:
        return dt.replace(tzinfo=timezone.utc)


def parse_ics(text):
    lines, events, cur = [], [], None
    for raw in text.splitlines():
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]  # folded line
        else:
            lines.append(raw)
    for line in lines:
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT" and cur is not None:
            events.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            key, value = line.split(":", 1)
            name, _, params = key.partition(";")
            name = name.upper()
            if name == "DTSTART":
                cur["start"] = ics_time(value, params)
            elif name == "ORGANIZER":
                cn = re.search(r"CN=\"?([^\";:]+)", params)
                cur["organizer"] = cn.group(1) if cn else value.replace("mailto:", "")
            elif name in ("SUMMARY", "LOCATION", "URL", "DESCRIPTION"):
                cur[name.lower()] = ics_unescape(value)
    return events


def collect_events(feeds, companies, days, only_companies):
    """companies: {display name: niche} of companies with remote developer jobs in this run."""
    try:
        from zoneinfo import ZoneInfo
        ny = ZoneInfo("America/New_York")
    except Exception:
        ny = timezone.utc
    now = datetime.now(timezone.utc)
    patterns = {name: re.compile(r"(?<![A-Za-z0-9])" + re.escape(name) + r"(?![A-Za-z0-9])", re.I)
                for name in companies if len(name) >= 3}
    rows, seen = [], set()
    for feed in feeds:
        try:
            events = parse_ics(fetch_text(feed))
        except Exception as e:
            print(f"  ! {feed[:60]}...: {e}")
            continue
        kept = 0
        for ev in events:
            start = ev.get("start")
            if not start or start < now or (start - now).days > days:
                continue
            venue = ev.get("location", "")
            if not NYC_VENUE.search(venue):
                continue  # online or outside New York
            text = " ".join([ev.get("summary", ""), ev.get("description", ""), ev.get("organizer", "")])
            hits = [name for name, pat in patterns.items() if pat.search(text)]
            job = {"title": ev.get("summary", ""), "department": "", "description": text}
            niche = classify_niches(job, "; ".join(dict.fromkeys(companies[h] for h in hits if companies[h])),
                                    min_hits=2)
            if hits:
                pass
            elif only_companies or not niche:
                continue
            url = ev.get("url") or next(iter(re.findall(r"https?://(?:lu\.ma|luma\.com)/\S+", ev.get("description", ""))), "")
            key = (ev.get("summary"), start)
            if key in seen:
                continue
            seen.add(key)
            rows.append({
                "date_ny": start.astimezone(ny).strftime("%Y-%m-%d %H:%M"),
                "event": ev.get("summary", ""),
                "venue": venue.replace("\n", ", "),
                "url": url.rstrip(".,)"),
                "hiring_companies": "; ".join(hits),
                "niche": niche,
                "organizer": ev.get("organizer", ""),
                "feed": feed[:80],
            })
            kept += 1
        print(f"  {feed[:60]}...: {len(events)} events, kept {kept}")
    rows.sort(key=lambda r: (r["hiring_companies"] == "", r["date_ny"]))
    return rows


FIELDS = ["company", "niche", "title", "remote_scope", "nyc_hq", "work_format", "location",
          "department", "posted", "url", "scope_evidence", "source"]

# Titles that contain "engineer" but are not developer jobs
NON_DEV_TITLE = re.compile(
    r"\b(sales|solutions?|support|customer|success|field|pre-?sales|recruit\w*|talent|account|"
    r"marketing|partner\w*|implementation|onboarding|technical writer)\b", re.I)


def nyc_status_from_jobs(jobs):
    """Guess where a company is based from the locations of its open jobs.
    The most common office city is taken as the main office."""
    counts = Counter()
    for j in jobs:
        for part in re.split(r"[;|/]|\bor\b", j["location"] or ""):
            part = part.strip(" ,-")
            if not part or WORLDWIDE.search(part) or re.fullmatch(r"(?i)remote.*", part) and not NYC_TEXT.search(part):
                continue
            if NYC_TEXT.search(part):
                counts["NYC"] += 1
            else:
                counts[part.split(",")[0].strip().title()] += 1
    if not counts:
        return "likely (HN post says NYC; all jobs remote)"
    top, top_n = counts.most_common(1)[0]
    if counts["NYC"] and counts["NYC"] >= top_n:
        return "yes (most office jobs in NYC)"
    if counts["NYC"]:
        return f"no (main office {top}, also NYC)"
    return f"no (offices: {top})"


def is_fresh(posted, max_age_days):
    try:
        d = datetime.strptime(posted[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return True  # unknown date: keep, the source lists only open jobs
    return (datetime.now(timezone.utc) - d).days <= max_age_days


def main():
    ap = argparse.ArgumentParser(description="Collect remote developer jobs at NYC Web3/AI/Healthtech companies")
    ap.add_argument("--out", default="jobs.csv")
    ap.add_argument("--companies",
                    help='JSON file: [["Name", "Web3", "greenhouse", "board", "Name"], ...]')
    ap.add_argument("--check", action="store_true", help="only test company boards, write no CSV")
    ap.add_argument("--scope", choices=["worldwide", "europe", "remote", "any"], default="remote",
                    help="remote (default): Worldwide + Europe/EMEA + US-only remote roles; "
                         "worldwide: only hire-from-anywhere; europe: Worldwide + Europe/EMEA; "
                         "any: everything incl. office, other regions and unclear")
    ap.add_argument("--include-likely", action="store_true",
                    help="also keep companies only 'likely' in NYC (HN post says NYC, but job "
                         "locations can't confirm it)")
    ap.add_argument("--max-age-days", type=int, default=45,
                    help="drop HN / aggregator posts older than this (default 45). Company job boards "
                         "list only open jobs, so they are not filtered by age")
    ap.add_argument("--all-roles", action="store_true", help="include non-developer roles")
    ap.add_argument("--no-hn", action="store_true", help="skip Hacker News 'Who is hiring?'")
    ap.add_argument("--hn-months", type=int, default=2, help="monthly HN threads to read (default 2)")
    ap.add_argument("--no-aggregators", action="store_true", help="skip RemoteOK / Himalayas / Jobicy")
    ap.add_argument("--himalayas-pages", type=int, default=15, help="pages of 20 newest Himalayas jobs")
    ap.add_argument("--events", action="store_true",
                    help="also find upcoming New York events (iCal feeds) -> events.csv")
    ap.add_argument("--events-ics", action="append", default=[], metavar="URL",
                    help="an iCal feed to read for --events (repeatable), e.g. Luma NYC 'Add iCal Subscription' link")
    ap.add_argument("--events-days", type=int, default=90, help="look this many days ahead (default 90)")
    ap.add_argument("--events-only-companies", action="store_true",
                    help="keep only events that mention a company from jobs.csv (default: also Web3/AI/Healthcare events)")
    ap.add_argument("--events-out", default="events.csv")
    args = ap.parse_args()

    companies = [list(c) + ["yes (curated list)"] for c in COMPANIES]
    if args.companies:
        with open(args.companies, encoding="utf-8") as f:
            companies = [list(c) + ["yes (your list)"] for c in json.load(f)]

    def nyc_ok(status):
        return status.startswith("yes") or (args.include_likely and status.startswith("likely"))

    rows, problems, seen_urls = [], [], set()
    stats = Counter()

    def add(company, default_niche, job, nyc_hq, source, check_age):
        if not job["url"] or job["url"] in seen_urls:
            return False
        if not nyc_ok(nyc_hq):
            stats["not NYC"] += 1
            return False
        if not args.all_roles and (not ENGINEERING_TITLE.search(job["title"]) or NON_DEV_TITLE.search(job["title"])):
            return False
        if check_age and not is_fresh(job["posted"], args.max_age_days):
            stats["too old"] += 1
            return False
        if job.get("expires") and job["expires"] < datetime.now(timezone.utc):
            stats["expired"] += 1
            return False
        niche = classify_niches(job, default_niche)
        if not niche:  # outside Web3 / AI / Healthcare
            return False
        fmt, scope, evidence = classify_remote(job)
        if args.scope == "worldwide" and not scope.startswith("Worldwide"):
            return False
        if args.scope == "europe" and not (scope.startswith("Worldwide") or "Europe" in scope):
            return False
        if args.scope == "remote" and not (scope.startswith("Worldwide") or "Europe" in scope
                                           or scope == "US only"):
            return False
        seen_urls.add(job["url"])
        rows.append({
            "company": company, "niche": niche, "title": job["title"], "remote_scope": scope,
            "nyc_hq": nyc_hq, "work_format": fmt, "location": job["location"],
            "department": job["department"], "posted": job["posted"], "url": job["url"],
            "scope_evidence": (evidence or "")[:150], "source": source,
        })
        return True

    # 1) Hacker News: find companies whose post names NYC, and their job boards
    hn_posts, hn_boards = [], {}
    if not args.no_hn:
        print("Hacker News 'Who is hiring?' ...")
        try:
            hn_posts, hn_boards = hn_who_is_hiring(args.hn_months)
        except Exception as e:
            print(f"  ! HN failed: {e}")
        known = {(c[2], c[3].lower()) for c in companies}
        post_niche = {norm_company(p["company"]): classify_niches(p, "", min_hits=2) for p in hn_posts}
        added = 0
        for (platform, slug), company in hn_boards.items():
            if (platform, slug.lower()) not in known:
                niche = post_niche.get(norm_company(company), "")
                companies.append([company, niche, platform, slug, None, "HN"])
                known.add((platform, slug.lower()))
                added += 1
        print(f"  {len(hn_posts)} posts mention NYC, {added} new company job boards found")

    # 2) Company job boards. For companies found via HN, the NYC check is redone from the
    #    locations of their open jobs: NYC must be their main office city.
    nyc_names, fetched, company_niche = {}, set(), {}
    for c in companies:
        name, niche, platform, slug, must_mention, nyc_hq = c
        print(f"→ {name} ({platform}/{slug}) ...", end=" ", flush=True)
        jobs, status = fetch_company(platform, slug, must_mention)
        if status != "ok":
            print(status)
            problems.append(f"{name}: {status}")
            continue
        if nyc_hq == "HN":
            nyc_hq = nyc_status_from_jobs(jobs)
        nyc_names[norm_company(name)] = nyc_hq
        company_niche[norm_company(name)] = niche
        fetched.add(norm_company(name))
        if args.check:
            print(f"ok, {len(jobs)} jobs, NYC: {nyc_hq}")
            continue
        kept = sum(add(name, niche, j, nyc_hq, f"{j['source']}:{slug}", False) for j in jobs)
        print(f"{len(jobs)} jobs, kept {kept}  [NYC: {nyc_hq}]")

    if args.check:
        print("\nProblems:\n  " + "\n  ".join(problems) if problems else "\nAll boards OK")
        return

    # 3) HN posts of companies without a readable job board: NYC is only "likely"
    for p in hn_posts:
        nyc_names.setdefault(norm_company(p["company"]), "likely (HN post says NYC)")
        company_niche.setdefault(norm_company(p["company"]), classify_niches(p, "", min_hits=2))
    kept = sum(add(p["company"], classify_niches(p, "", min_hits=2), p,
                   nyc_names[norm_company(p["company"])], p["source"], True)
               for p in hn_posts if norm_company(p["company"]) not in fetched)
    if hn_posts:
        print(f"HN posts kept: {kept}")

    # 4) Remote-job aggregators: only companies already known to be in NYC
    if not args.no_aggregators:
        for label, fetch in (("RemoteOK", from_remoteok),
                             ("Himalayas", lambda: from_himalayas(args.himalayas_pages)),
                             ("Jobicy", from_jobicy)):
            print(f"{label} ...", end=" ", flush=True)
            try:
                jobs = fetch()
            except Exception as e:
                print(f"failed: {e}")
                continue
            kept = sum(add(j["company"], company_niche.get(norm_company(j["company"]), ""), j,
                           nyc_names.get(norm_company(j["company"]), "unknown"),
                           label, True) for j in jobs)
            print(f"{len(jobs)} jobs, kept {kept}")

    order = {"Worldwide": 0, "Europe/EMEA": 1, "US + Europe": 2, "US only": 3}
    rows.sort(key=lambda r: (min([v for k, v in order.items() if r["remote_scope"].startswith(k)] or [9]),
                             r["company"], r["title"]))

    # utf-8-sig so Excel opens accents correctly
    with open(args.out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)

    print(f"\nSaved {len(rows)} jobs to {args.out}  (scope: {args.scope})")
    if stats:
        print("Dropped: " + ", ".join(f"{k}: {v}" for k, v in stats.items()))
    if problems:
        print("Skipped boards (fix board name in COMPANIES):\n  " + "\n  ".join(problems))

    if args.events:
        feeds = EVENT_FEEDS + args.events_ics
        print("\nEvents in New York ...")
        if not feeds:
            print("  No iCal feeds. Open https://luma.com/nyc, click 'Add iCal Subscription', copy the link and run:\n"
                  '  python3 nyc_jobs.py --events --events-ics "<link>"')
            return
        hiring = {}
        for r in rows:  # companies with remote developer jobs in this run
            hiring.setdefault(r["company"], r["niche"])
        ev_rows = collect_events(feeds, hiring, args.events_days, args.events_only_companies)
        with open(args.events_out, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=EVENT_FIELDS)
            w.writeheader()
            w.writerows(ev_rows)
        n_co = sum(1 for r in ev_rows if r["hiring_companies"])
        print(f"Saved {len(ev_rows)} events to {args.events_out} ({n_co} mention a hiring company)")


if __name__ == "__main__":
    main()
