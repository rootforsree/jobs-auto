#!/usr/bin/env python3
"""jobs-auto engine: daily pipeline for friend job applications.

Reads profiles/*.json, fetches public Greenhouse, Lever, Workable and
SmartRecruiters boards, scores each job against each profile, dedupes
against tracker.db so a job is never queued twice for the same person,
and queues new matches
above the profile threshold as ready_to_submit packets.

It never submits an application itself. Real submission needs each
friend's recorded consent plus a browser agent that fills the company
form. submit_greenhouse() is the clean boundary for that step: it
writes one JSON packet per queued job with every form field prefilled.

Usage:
  python3 engine.py scan [--profile NAME] [--dry-run]
  python3 engine.py queue [--profile NAME]
  python3 engine.py status
"""
import argparse, json, os, re, sqlite3, sys, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
try:
    from workauth_signals import classify as classify_workauth, is_opt_profile
except Exception:
    classify_workauth = None
    is_opt_profile = lambda profile: bool(profile.get("sponsorship_needed"))
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
PROFILES_DIR = os.path.join(ROOT, "profiles")
QUEUE_DIR = os.path.join(ROOT, "queue")
DB_PATH = os.path.join(ROOT, "tracker.db")

# Greenhouse boards verified live 2026-12-23, reused from jobs-cli.
GREENHOUSE_BOARDS = ["datadog", "cloudflare", "figma", "airbnb", "robinhood",
    "coinbase", "stripe", "anthropic", "vercel", "samsara", "databricks",
    "mongodb", "elastic", "airtable", "block", "twilio", "okta", "gitlab",
    "dropbox", "pinterest", "reddit", "discord", "instacart", "affirm",
    "brex", "gusto", "sofi", "lyft",
    # Sponsor-heavy additions verified live 2026-12-23 with counts:
    # 6sense 34, asana 115, boxinc 131, braze 389, customerio 12,
    # dialpad 15, doximity 14, fivetran 172, flatironhealth 39,
    # ginkgobioworks 16, intercom 165, klaviyo 114, launchdarkly 29,
    # mixpanel 43, newrelic 39, oscar 161, pagerduty 47,
    # recursionpharmaceuticals 26, salesloft 20, smartsheet 75,
    # waymo 306, zocdoc 62, zoominfo 78, zscaler 320.
    # Excluded on purpose despite volume: spacex 3634 and rocketlab 583
    # (US-person/export-control roles), lucidmotors 614, defense boards.
    "6sense", "asana", "boxinc", "braze", "customerio", "dialpad",
    "doximity", "fivetran", "flatironhealth", "ginkgobioworks",
    "intercom", "klaviyo", "launchdarkly", "mixpanel", "newrelic",
    "oscar", "pagerduty", "recursionpharmaceuticals", "salesloft",
    "smartsheet", "waymo", "zocdoc", "zoominfo", "zscaler"]

# Ashby public boards (api.ashbyhq.com/posting-api/job-board/<slug>).
# Verified live 2026-12-23 with counts: 1password 61, anyscale 21,
# baseten 116, cognition 188, coder 23, drata 7, elevenlabs 70,
# harvey 329, linear 30, midjourney 10, modal 73, notion 174,
# openai 885, perplexity 152, pika 12, railway 7, ramp 178,
# render 48, replit 31, secureframe 12, sierra 194, supabase 78,
# vanta 39, workos 29.
ASHBY_BOARDS = ["1password", "anyscale", "baseten", "cognition", "coder",
    "drata", "elevenlabs", "harvey", "linear", "midjourney", "modal",
    "notion", "openai", "perplexity", "pika", "railway", "ramp",
    "render", "replit", "secureframe", "sierra", "supabase", "vanta",
    "workos"]

# Sponsor tags per board slug. Categories the owner named: accepts STEM OPT,
# sponsors new H-1B, accepts H-1B transfer. Evidence levels:
#   strong   = USCIS H-1B Employer Data Hub approvals found in research
#              2026-12-23 (counts in data/SOURCES.md)
#   reported = on a reported-sponsor list, no count checked
#   likely   = large employer with known sponsor history, unverified here
# STEM OPT needs E-Verify enrollment plus Form I-983; no public bulk
# E-Verify list was verified, so stem_opt is "likely" at best, never
# claimed as fact. H-1B transfer is the same petition type as new H-1B
# minus the lottery, so transfer follows new-H-1B evidence.
SPONSOR_TAGS = {
    "openai": {"h1b_new": "strong", "h1b_transfer": "strong", "stem_opt": "likely"},
    "waymo": {"h1b_new": "strong", "h1b_transfer": "strong", "stem_opt": "likely"},
    "zscaler": {"h1b_new": "strong", "h1b_transfer": "strong", "stem_opt": "likely"},
    "notion": {"h1b_new": "strong", "h1b_transfer": "strong", "stem_opt": "likely"},
    "klaviyo": {"h1b_new": "strong", "h1b_transfer": "strong", "stem_opt": "likely"},
    "ramp": {"h1b_new": "reported", "h1b_transfer": "reported", "stem_opt": "likely"},
    "anthropic": {"h1b_new": "strong", "h1b_transfer": "strong", "stem_opt": "likely"},
    "datadog": {"h1b_new": "strong", "h1b_transfer": "strong", "stem_opt": "likely"},
    "spotify": {"h1b_new": "strong", "h1b_transfer": "strong", "stem_opt": "likely"},
    "palantir": {"h1b_new": "reported", "h1b_transfer": "reported", "stem_opt": "likely"},
}
for _slug in (GREENHOUSE_BOARDS + ASHBY_BOARDS):
    SPONSOR_TAGS.setdefault(_slug, {"h1b_new": "likely",
        "h1b_transfer": "likely", "stem_opt": "likely"})

# Lever public boards (api.lever.co/v0/postings/<board>?mode=json).
# Best effort: a board that 404s is skipped, never fatal.
LEVER_BOARDS = ["spotify", "palantir", "anchorage"]  # anchorage 9 verified 2026-12-23

# Workable public boards (apply.workable.com/api/v1/widget/accounts/<slug>).
# Only slugs verified live 2026-12-23 with counts: payabli 12,
# datavisor-jobs 27, koothjobs 23, jiffyshirts 7, huggingface 7.
# Aggregator boards (pavago 2626, raydar 875) verified but left out:
# they repost other companies' jobs and would flood the queue.
WORKABLE_BOARDS = ["payabli", "datavisor-jobs", "koothjobs",
    "jiffyshirts", "huggingface", "goglobal"]  # goglobal 51 verified 2026-12-23

# SmartRecruiters public boards
# (api.smartrecruiters.com/v1/companies/<identifier>/postings).
# Only identifiers verified live 2026-12-23 with counts: Freshworks
# 116, IFS1 229, NBCUniversal3 425. EVERSANA1 (202) also verified,
# left out as healthcare staffing. Visa, Bosch, Ubisoft and IKEA
# answered with totalFound 0, so famous names prove nothing here:
# verify a live count before adding any identifier.
SMARTRECRUITERS_BOARDS = ["Freshworks", "IFS1", "NBCUniversal3",
    "AveryDennison", "EVERSANA1"]  # 433 and 202 verified 2026-12-23; BoschGroup 4855 excluded, mostly non-US

DEFAULT_SKIP = ["intern", "new grad", "university", "manager", "director",
    "sales", "recruiter", "android", "ios", "mobile", "chip", "hardware",
    "firmware", "support", "solutions architect"]


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS applications (
        id INTEGER PRIMARY KEY,
        person TEXT NOT NULL,
        company TEXT NOT NULL,
        title TEXT NOT NULL,
        url TEXT NOT NULL,
        job_id TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT 'greenhouse',
        location TEXT,
        status TEXT NOT NULL DEFAULT 'queued',
        score INTEGER NOT NULL DEFAULT 0,
        tailored_resume_path TEXT,
        packet_path TEXT,
        applied_at TEXT,
        created_at TEXT NOT NULL,
        notes TEXT,
        UNIQUE(person, job_id)
    );
    CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY,
        application_id INTEGER,
        person TEXT,
        kind TEXT NOT NULL,
        detail TEXT,
        created_at TEXT NOT NULL
    );
    """)
    conn.commit()
    return conn


def log_event(conn, kind, detail, person=None, application_id=None):
    conn.execute("INSERT INTO events (application_id, person, kind, detail, created_at)"
                 " VALUES (?, ?, ?, ?, ?)",
                 (application_id, person, kind, detail, now()))


def load_profiles(only=None):
    profiles = []
    for fn in sorted(os.listdir(PROFILES_DIR)):
        if not fn.endswith(".json"):
            continue
        # Answer-bank files live beside profiles. They are not profiles.
        if fn.endswith(".answers.json") or fn.startswith("answers."):
            continue
        with open(os.path.join(PROFILES_DIR, fn)) as f:
            p = json.load(f)
        p["_file"] = fn
        if only:
            if p["name"].lower() != only.lower() and fn[:-5].lower() != only.lower():
                continue
        elif p["name"].upper().startswith("EXAMPLE"):
            continue  # fake profile only runs when named on purpose
        profiles.append(p)
    return profiles


def fetch_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "jobs-auto/0.1"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.load(r)


def fetch_greenhouse(board):
    data = fetch_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs")
    out = []
    for j in data.get("jobs", []):
        out.append({
            "job_id": f"greenhouse:{board}:{j['id']}",
            "company": board,
            "title": j.get("title", ""),
            "location": (j.get("location") or {}).get("name", ""),
            "url": j.get("absolute_url", ""),
            "source": "greenhouse",
            "updated_at": j.get("updated_at", ""),
        })
    return out


def fetch_lever(board):
    data = fetch_json(f"https://api.lever.co/v0/postings/{board}?mode=json")
    out = []
    for j in data:
        cats = j.get("categories") or {}
        out.append({
            "job_id": f"lever:{board}:{j['id']}",
            "company": board,
            "title": j.get("text", ""),
            "location": cats.get("location", "") or "",
            "url": j.get("hostedUrl", ""),
            "source": "lever",
            "updated_at": str(j.get("createdAt", "")),
        })
    return out


def fetch_ashby(board):
    data = fetch_json(f"https://api.ashbyhq.com/posting-api/job-board/{board}")
    out = []
    for j in data.get("jobs", []):
        out.append({
            "job_id": f"ashby:{board}:{j['id']}",
            "company": board,
            "title": j.get("title", ""),
            "location": j.get("location", "") or "",
            "url": j.get("applyUrl") or j.get("jobUrl", ""),
            "source": "ashby",
            "updated_at": j.get("publishedAt", "") or "",
        })
    return out


def fetch_workable(board):
    # Widget API without details=true: same jobs, no description HTML.
    data = fetch_json(f"https://apply.workable.com/api/v1/widget/accounts/{board}")
    out = []
    for j in data.get("jobs", []):
        parts = [j.get("city"), j.get("state"), j.get("country")]
        location = ", ".join(p for p in parts if p)
        if j.get("telecommuting"):
            location = "Remote" + (f", {location}" if location else "")
        out.append({
            "job_id": f"workable:{board}:{j['shortcode']}",
            "company": board,
            "title": j.get("title", ""),
            "location": location,
            "url": f"https://apply.workable.com/{board}/j/{j['shortcode']}/apply",
            "source": "workable",
            "updated_at": j.get("published_on", "") or "",
        })
    return out


def fetch_smartrecruiters(board):
    # List API pages at limit 100; totalFound bounds the loop and the
    # page cap bounds a board that grows without limit.
    out, offset = [], 0
    for _ in range(20):
        data = fetch_json(
            f"https://api.smartrecruiters.com/v1/companies/{board}"
            f"/postings?limit=100&offset={offset}")
        page = data.get("content", [])
        for j in page:
            loc = j.get("location") or {}
            location = loc.get("fullLocation") or ", ".join(
                p for p in (loc.get("city"), loc.get("region"),
                            loc.get("country")) if p)
            if loc.get("remote") and "remote" not in location.lower():
                location = "Remote" + (f", {location}" if location else "")
            out.append({
                "job_id": f"smartrecruiters:{board}:{j['id']}",
                "company": board,
                "title": j.get("name", ""),
                "location": location,
                # Id-only posting URL verified live; slug is cosmetic.
                # Apply form is this URL plus ?oga=true (DataDome gated).
                "url": f"https://jobs.smartrecruiters.com/{board}/{j['id']}",
                "source": "smartrecruiters",
                "updated_at": j.get("releasedDate", "") or "",
            })
        offset += len(page)
        if not page or offset >= (data.get("totalFound") or 0):
            break
    return out


def fetch_all():
    jobs, errors = [], []
    for board in GREENHOUSE_BOARDS:
        try:
            jobs += fetch_greenhouse(board)
        except Exception as e:
            errors.append(f"greenhouse/{board}: {e}")
    for board in LEVER_BOARDS:
        try:
            jobs += fetch_lever(board)
        except Exception as e:
            errors.append(f"lever/{board}: {e}")
    for board in ASHBY_BOARDS:
        try:
            jobs += fetch_ashby(board)
        except Exception as e:
            errors.append(f"ashby/{board}: {e}")
    for board in WORKABLE_BOARDS:
        try:
            jobs += fetch_workable(board)
        except Exception as e:
            errors.append(f"workable/{board}: {e}")
    for board in SMARTRECRUITERS_BOARDS:
        try:
            jobs += fetch_smartrecruiters(board)
        except Exception as e:
            errors.append(f"smartrecruiters/{board}: {e}")
    return jobs, errors


SPONSORS_PATH = os.path.join(ROOT, "data", "h1b_sponsors.json")
_sponsor_cache = None


def load_sponsors():
    """Board slug and company name -> sponsor record. Empty if no data."""
    global _sponsor_cache
    if _sponsor_cache is None:
        _sponsor_cache = {}
        try:
            with open(SPONSORS_PATH) as f:
                for e in json.load(f).get("companies", []):
                    if e.get("board_slug"):
                        _sponsor_cache[e["board_slug"].lower()] = e
                    _sponsor_cache.setdefault(e["company"].lower(), e)
        except (OSError, ValueError):
            pass
    return _sponsor_cache


def sponsor_info(job):
    """Known sponsor, rare sponsor, or unknown. Unknown is neutral:
    it means unverified in data/h1b_sponsors.json, not non-sponsor."""
    rec = load_sponsors().get((job.get("company") or "").lower())
    if not rec:
        return {"sponsor_status": "unknown", "cap_exempt": False,
                "accepts_stem_opt": False, "sponsors_new_h1b": False,
                "h1b_transfer": False, "h1b_filings_recent": None}
    return {"sponsor_status": rec.get("sponsor_status", "unknown"),
            "cap_exempt": bool(rec.get("cap_exempt")),
            "accepts_stem_opt": bool(rec.get("accepts_stem_opt")),
            "sponsors_new_h1b": bool(rec.get("sponsors_new_h1b")),
            "h1b_transfer": bool(rec.get("h1b_transfer")),
            "h1b_filings_recent": rec.get("h1b_filings_recent")}


def score_job(job, profile, sponsors_only=False):
    """Score one job for one profile. -1 means hard reject."""
    title = job["title"].lower()
    loc = job["location"].lower()
    skip = DEFAULT_SKIP + [w.lower() for w in profile.get("skip_words", [])]
    if any(re.search(r"\b" + re.escape(w) + r"\b", title) for w in skip):
        return -1
    # Role match: any target role phrase, or its key words, in the title.
    s = 0
    role_hit = False
    for role in profile.get("target_roles", []):
        r = role.lower()
        if r in title:
            s += 4
            role_hit = True
        elif "frontend" in r and ("front end" in title or "front-end" in title):
            s += 4
            role_hit = True
        elif "full" in r and "stack" in r and "full" in title and "stack" in title:
            s += 4
            role_hit = True
        elif "software engineer" in r and "software engineer" in title:
            s += 3
            role_hit = True
    if not role_hit:
        return -1
    # Seniority fit.
    seniority = (profile.get("seniority") or "").lower()
    if seniority in ("junior", "mid") and any(w in title for w in ("senior", "staff", "principal")):
        s -= 2
    if seniority == "senior" and "senior" in title:
        s += 1
    # Location fit.
    want = [w.lower() for w in profile.get("locations", [])]
    loc_hit = False
    for w in want:
        if w == "remote us" and "remote" in loc and any(
                x in loc for x in ("us", "united states", "usa", "america")):
            s += 2
            loc_hit = True
        elif w in loc:
            s += 3
            loc_hit = True
    if "remote" in loc and not loc_hit:
        return -1  # remote somewhere else
    if want and not loc_hit:
        return -1
    # Skill words in title are a small bonus. Full description scoring is
    # the resume tailoring agent's job, not the scanner's.
    for skill in profile.get("skills", []):
        if skill.lower() in title:
            s += 1
    # Sponsorship fit. Only matters when the person needs sponsorship.
    # Known sponsors rank up, rare sponsors rank down, unknown stays
    # neutral and is flagged in the packet. --sponsors-only drops
    # everything that is not a known sponsor.
    visa = (profile.get("visa_status") or "other").lower()
    if profile.get("sponsorship_needed") or sponsors_only or visa != "other":
        info = sponsor_info(job)
        status = info["sponsor_status"]
        if sponsors_only and status != "known_sponsor":
            return -1
        if visa in ("stem_opt", "h1b_new"):
            # Lottery decides. New-H-1B registration history is gold,
            # cap-exempt skips the lottery, transfer-only helps little.
            if info["sponsors_new_h1b"] and not info["cap_exempt"]:
                s += 4
            elif info["cap_exempt"]:
                s += 3
            elif info["h1b_transfer"]:
                s += 1
            elif status == "rare_sponsor":
                s -= 3
        elif visa == "h1b_transfer":
            # Already on H-1B. No lottery. Any sponsor with transfer
            # history is a real target.
            if info["h1b_transfer"] or info["cap_exempt"]:
                s += 3
            elif status == "rare_sponsor":
                s -= 3
        elif status == "known_sponsor":
            s += 3
        elif status == "rare_sponsor":
            s -= 3
    return s


SALARY_NOTE = (
    "Do not invent a salary number. If salary_expectation is set, use it "
    "exactly as written. If it is blank and a form requires a number, "
    "leave that application for human review.")

ANSWER_KEYS = ("work_authorization", "sponsorship_needed",
               "salary_expectation", "salary_expectation_note",
               "notice_period", "how_heard", "hear_about_us", "eeo_decline",
               "relocation", "remote_preference", "current_company",
               "linkedin_url", "github_url")


def load_answers(profile):
    """Merge the answer bank for one profile. Backward compatible.

    Sources, in order: profile fields, an inline profile["answers"] dict,
    then an answers file. The file is profile["answers_file"] when set,
    else profiles/<firstname>.answers.json, else the profile file stem
    plus .answers.json. Empty values in a later source never erase a
    real value from an earlier one.
    """
    answers = {
        "work_authorization": profile.get("work_auth") or "",
        "sponsorship_needed": profile.get("sponsorship_needed"),
        "salary_expectation": profile.get("salary_expectation") or "",
        "salary_expectation_note": SALARY_NOTE,
        "notice_period": profile.get("notice_period") or "",
        "how_heard": profile.get("how_heard") or profile.get("hear_about_us") or "",
        "hear_about_us": profile.get("hear_about_us") or profile.get("how_heard") or "",
        "eeo_decline": profile.get("eeo_decline", True),
        "relocation": profile.get("relocation", False),
        "remote_preference": profile.get("remote_preference") or "",
        "current_company": profile.get("current_company") or "",
        "linkedin_url": profile.get("linkedin_url") or "",
        "github_url": profile.get("github_url") or "",
    }
    sources = []
    if isinstance(profile.get("answers"), dict):
        sources.append(profile["answers"])
    candidates = []
    if profile.get("answers_file"):
        candidates.append(profile["answers_file"])
    first = re.sub(r"[^a-z0-9]", "", profile["name"].split()[0].lower())
    if first:
        candidates.append(os.path.join(PROFILES_DIR, first + ".answers.json"))
    if profile.get("_file"):
        stem = profile["_file"][:-5]
        candidates.append(os.path.join(PROFILES_DIR, stem + ".answers.json"))
        candidates.append(os.path.join(PROFILES_DIR, stem.lower() + ".answers.json"))
    seen_paths = set()
    for cand in candidates:
        paths = [cand] if os.path.isabs(cand) else [
            os.path.join(ROOT, cand), os.path.join(PROFILES_DIR, cand), cand]
        for path in paths:
            real = os.path.abspath(path)
            if real in seen_paths or not os.path.exists(real):
                continue
            seen_paths.add(real)
            try:
                with open(real) as f:
                    data = json.load(f)
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                sources.append(data)
            break
    for src in sources:
        # Alias keys first, so canonical keys in the same file win.
        if src.get("work_auth") not in (None, ""):
            answers["work_authorization"] = src["work_auth"]
        for key in ANSWER_KEYS:
            val = src.get(key)
            if val not in (None, ""):
                answers[key] = val
    # Keep the two spellings of the same answer in sync.
    heard = answers.get("hear_about_us") or answers.get("how_heard") or ""
    answers["hear_about_us"] = heard
    answers["how_heard"] = answers.get("how_heard") or heard
    if not answers.get("salary_expectation_note"):
        answers["salary_expectation_note"] = SALARY_NOTE
    return answers


def build_packet(profile, job, score):
    """Every field an ATS apply form asks for, prefilled.
    A browser agent consumes this packet and submits. Nothing here sends."""
    first, _, last = profile["name"].partition(" ")
    answers = load_answers(profile)
    return {
        "status": "ready_to_submit",
        "created_at": now(),
        "person": profile["name"],
        "company": job["company"],
        "title": job["title"],
        "url": job["url"],
        "job_id": job["job_id"],
        "source": job["source"],
        "location": job["location"],
        "score": score,
        "workauth_signal": job.get("workauth_signal"),
        "sponsor_tags": SPONSOR_TAGS.get(job["company"], {}),
        "sponsorship": sponsor_info(job),
        "auto_submit": bool(profile.get("auto_submit")),
        "consent_recorded_date": profile.get("consent_recorded_date"),
        "answer_bank": answers,
        "form_fields": {
            "first_name": first,
            "last_name": last,
            "email": profile.get("email"),
            "phone": profile.get("phone"),
            "location": profile.get("location"),
            "work_authorization": answers["work_authorization"],
            "sponsorship_needed": answers["sponsorship_needed"],
            "salary_expectation": answers["salary_expectation"],
            "salary_expectation_note": answers["salary_expectation_note"],
            "notice_period": answers["notice_period"],
            "how_heard": answers["how_heard"],
            "hear_about_us": answers["hear_about_us"],
            "eeo_decline": answers["eeo_decline"],
            "relocation": answers["relocation"],
            "remote_preference": answers["remote_preference"],
            "current_company": answers["current_company"],
            "resume_path": profile.get("resume_path"),
            "tailored_resume_path": None,
            "cover_letter_path": None,
            "linkedin_url": answers["linkedin_url"] or None,
            "github_url": answers["github_url"] or None,
        },
        "submitter_notes": (
            "Stub packet. A browser agent opens url, fills form_fields, "
            "attaches tailored_resume_path when the tailoring step sets it, "
            "and submits only if auto_submit is true and "
            "consent_recorded_date is set. Then it updates tracker.db "
            "status to applied with applied_at."),
    }


def submit_greenhouse(profile, job, score, conn):
    """Pluggable submitter boundary. Today it only writes the packet and
    records ready_to_submit. Swap this body for a browser-agent handoff
    later without touching the scanner, scorer, or tracker."""
    packet = build_packet(profile, job, score)
    safe_person = re.sub(r"[^A-Za-z0-9]+", "-", profile["name"]).strip("-")
    safe_job = re.sub(r"[^A-Za-z0-9]+", "-", job["job_id"]).strip("-")
    packet_path = os.path.join(QUEUE_DIR, f"{safe_person}__{safe_job}.json")
    os.makedirs(QUEUE_DIR, exist_ok=True)
    with open(packet_path, "w") as f:
        json.dump(packet, f, indent=2)
    return packet_path


def scan(only=None, dry_run=False, sponsors_only=False):
    """Scan boards and queue new matches. Returns a stats dict so the
    daily loop can report numbers without parsing printed output."""
    profiles = load_profiles(only)
    stats = {"profiles": [p["name"] for p in profiles], "jobs_fetched": 0,
             "board_errors": [], "matches": 0, "queued": 0,
             "per_profile": [], "dry_run": bool(dry_run)}
    if not profiles:
        print("No profiles to scan. Add profiles/<name>.json, or run "
              "--profile EXAMPLE to test with the fake one.")
        return stats
    jobs, errors = fetch_all()
    stats["jobs_fetched"] = len(jobs)
    stats["board_errors"] = errors
    print(f"Fetched {len(jobs)} jobs from {len(GREENHOUSE_BOARDS)} Greenhouse, "
          f"{len(LEVER_BOARDS)} Lever, {len(ASHBY_BOARDS)} Ashby, "
          f"{len(WORKABLE_BOARDS)} Workable and "
          f"{len(SMARTRECRUITERS_BOARDS)} SmartRecruiters boards.")
    if errors:
        print(f"Boards skipped ({len(errors)}): " + "; ".join(errors[:8]))
    conn = db()
    for profile in profiles:
        min_score = int(profile.get("min_score", 4))
        cap = int(profile.get("daily_apply_cap", 10))
        seen = {r["job_id"] for r in conn.execute(
            "SELECT job_id FROM applications WHERE person = ?", (profile["name"],))}
        today = datetime.now(timezone.utc).date().isoformat()
        queued_today = conn.execute(
            "SELECT COUNT(*) c FROM applications WHERE person = ? "
            "AND substr(created_at, 1, 10) = ?",
            (profile["name"], today)).fetchone()["c"]
        matches = []
        for job in jobs:
            if job["job_id"] in seen:
                continue
            s = score_job(job, profile, sponsors_only=sponsors_only)
            if s >= min_score:
                matches.append((s, job))
        if classify_workauth and is_opt_profile(profile):
            matches.sort(key=lambda x: -x[0])
            matches = matches[:max(cap * 3, cap)]
            adjusted = []
            for s0, job in matches:
                sig = job.get("workauth_signal")
                if sig is None and job.get("source") == "greenhouse":
                    board = job["job_id"].split(":")[1]
                    jid = job["job_id"].split(":")[2]
                    try:
                        detail = fetch_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}")
                        sig = classify_workauth(detail.get("content", ""))
                    except Exception:
                        sig = {"sponsor_signal": "unknown", "opt_signal": "unknown",
                               "clearance_required": False, "evidence": [],
                               "score_adjustment": 0,
                               "transfer_signal": "unknown",
                               "new_sponsorship_signal": "unknown"}
                    job["workauth_signal"] = sig
                adj = (sig or {}).get("score_adjustment", 0)
                adjusted.append((s0 + adj, job))
            matches = [(s0, j) for s0, j in adjusted if s0 >= min_score]
        matches.sort(key=lambda x: -x[0])
        room = max(0, cap - queued_today)
        to_queue = matches[:room]
        stats["matches"] += len(matches)
        stats["queued"] += len(to_queue)
        stats["per_profile"].append({
            "person": profile["name"], "matches": len(matches),
            "queued": len(to_queue), "queued_today_before": queued_today,
            "daily_apply_cap": cap, "min_score": min_score})
        print(f"\n{profile['name']}: {len(matches)} new matches at score "
              f">= {min_score}, cap {cap}/day, {queued_today} already queued "
              f"today, queueing {len(to_queue)}"
              + (" (dry run, nothing written)" if dry_run else ""))
        for s, job in to_queue:
            print(f"  [{s}] {job['company']} - {job['title']} - {job['location']}")
            print(f"      {job['url']}")
            if dry_run:
                continue
            packet_path = submit_greenhouse(profile, job, s, conn)
            cur = conn.execute(
                "INSERT OR IGNORE INTO applications (person, company, title, "
                "url, job_id, source, location, status, score, packet_path, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'ready_to_submit', "
                "?, ?, ?)",
                (profile["name"], job["company"], job["title"], job["url"],
                 job["job_id"], job["source"], job["location"], s,
                 packet_path, now()))
            if cur.rowcount:
                log_event(conn, "queued",
                          f"{job['company']} {job['title']} score {s}",
                          person=profile["name"],
                          application_id=cur.lastrowid)
        if not dry_run:
            log_event(conn, "scan",
                      f"{len(matches)} matches, {len(to_queue)} queued",
                      person=profile["name"])
            conn.commit()
    conn.close()
    return stats


def queue(only=None):
    conn = db()
    q = ("SELECT person, company, title, location, score, status, url, "
         "packet_path FROM applications WHERE status IN "
         "('queued', 'ready_to_submit')")
    args = []
    if only:
        q += " AND lower(person) = lower(?)"
        args.append(only)
    q += " ORDER BY score DESC, created_at"
    rows = conn.execute(q, args).fetchall()
    print(f"{len(rows)} application(s) waiting in queue.")
    for r in rows:
        print(f"  [{r['score']}] {r['person']} -> {r['company']} - "
              f"{r['title']} - {r['location']} ({r['status']})")
        print(f"      {r['url']}")
        print(f"      packet: {r['packet_path']}")
    conn.close()


def status():
    conn = db()
    total = conn.execute("SELECT COUNT(*) c FROM applications").fetchone()["c"]
    print(f"Tracker: {DB_PATH}")
    print(f"Total tracked applications: {total}")
    for r in conn.execute(
            "SELECT person, status, COUNT(*) c FROM applications "
            "GROUP BY person, status ORDER BY person, status"):
        print(f"  {r['person']}: {r['status']} = {r['c']}")
    print("Recent events:")
    for r in conn.execute(
            "SELECT created_at, person, kind, detail FROM events "
            "ORDER BY id DESC LIMIT 10"):
        print(f"  {r['created_at']} {r['person'] or '-'} {r['kind']}: {r['detail']}")
    conn.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("scan", help="fetch boards, score, queue new matches")
    sp.add_argument("--profile", help="only this profile (name or file stem)")
    sp.add_argument("--dry-run", action="store_true",
                    help="show matches, write nothing")
    sp.add_argument("--sponsors-only", action="store_true",
                    help="only known H-1B sponsors from data/h1b_sponsors.json")
    qp = sub.add_parser("queue", help="list ready_to_submit packets")
    qp.add_argument("--profile")
    sub.add_parser("status", help="tracker counts and recent events")
    a = p.parse_args()
    if a.cmd == "scan":
        scan(only=a.profile, dry_run=a.dry_run,
             sponsors_only=a.sponsors_only)
    elif a.cmd == "queue":
        queue(only=a.profile)
    else:
        status()
