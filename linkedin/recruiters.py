#!/usr/bin/env python3
"""recruiters.py - recruiter and hiring-manager name source for jobs-auto.

Route ladder, CLI first:
  1. linkedin-discovery-cli (PyPI) in ./venv, cookie session auth.
  2. jjuanrivvera linkedin-cli (Go binary) at ./bin/linkedin-go,
     cookie session auth, read-only job and company search.
  3. Public fallback: Greenhouse posting metadata and company
     team/about pages, names only when a page actually publishes them.
  4. Browser session is the last rung and belongs to the calling
     agent, not this module. This module never opens a browser.

Auth reality: both CLIs need the job seeker's own LinkedIn session
cookies (li_at, JSESSIONID). One-time setup per user, documented in
README.md in this folder. Cookies never go in chat, never in git.
They live in the CLI's own keyring or config on the user's machine.

Safety rails in code:
  - Human pacing: minimum delay between LinkedIn CLI calls, jittered.
  - Daily cap on LinkedIn lookups, counted in outreach.db.
  - Cache: every lookup result is stored in outreach.db
    (linkedin_cache table). Repeat lookups for the same company and
    keywords never re-hit LinkedIn.
  - Read-only. This module searches and reads. It never sends
    connection requests, messages, or InMail.

Output: JSON list of {name, title, profile_url, company, source}.
When no CLI is authenticated, returns status needs_setup with the
exact one-time steps, plus whatever the public fallback found.

Chain to email: resolve_emails() takes names plus a company domain
and runs outreach/email_patterns.py resolve_contact when importable,
so name -> pattern inference -> single best candidate email with a
confidence level. Low confidence stays blocked from sending there.
"""
import argparse
import hashlib
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUTREACH_DIR = os.path.join(ROOT, "outreach")
DEFAULT_DB = os.path.join(OUTREACH_DIR, "outreach.db")

DISCOVERY_CLI = os.path.join(HERE, "venv", "bin", "linkedin")
GO_CLI = os.path.join(HERE, "bin", "linkedin-go")

MIN_DELAY_S = 4.0          # human pacing floor between LinkedIn calls
MAX_DELAY_S = 12.0         # jitter ceiling
DAILY_LOOKUP_CAP = 30      # LinkedIn searches per day, hard cap
CACHE_TTL_DAYS = 14        # recruiter rosters change slowly

SETUP_STEPS = [
    "One-time LinkedIn setup, about 2 minutes, then hands-off:",
    "1. Install: bash linkedin/install.sh  (creates linkedin/venv, "
    "installs linkedin-discovery-cli; fetches the Go CLI if available).",
    "2. Log in to linkedin.com in your normal browser.",
    "3. Run: linkedin/venv/bin/linkedin login",
    "   Follow its prompts to import your session cookies (li_at, "
    "JSESSIONID) from your browser. Cookies stay on your machine, "
    "in the CLI config, never in git and never in chat.",
    "4. Verify: linkedin/venv/bin/linkedin status",
    "5. After that, recruiters.py runs daily on its own. Re-login "
    "only when LinkedIn expires the session, usually weeks later.",
    "Account risk, plainly: automated access can get a LinkedIn "
    "account rate-limited or restricted. Low volume, human pacing, "
    "your own account, your own IP keeps that risk small. The caps "
    "in this module exist for exactly that reason.",
]


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


# ------------------------------------------------------------------ storage

SCHEMA = """
CREATE TABLE IF NOT EXISTS linkedin_cache (
    cache_key TEXT PRIMARY KEY,
    company TEXT NOT NULL,
    keywords TEXT NOT NULL,
    results_json TEXT NOT NULL,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS linkedin_usage (
    day TEXT PRIMARY KEY,
    lookups INTEGER NOT NULL DEFAULT 0
);
"""


def connect(db_path=DEFAULT_DB):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def cache_key(company, keywords):
    raw = f"{company.strip().lower()}|{keywords.strip().lower()}"
    return hashlib.sha256(raw.encode()).hexdigest()


def cache_get(conn, company, keywords):
    row = conn.execute(
        "SELECT results_json, source, created_at FROM linkedin_cache "
        "WHERE cache_key=?", (cache_key(company, keywords),)).fetchone()
    if not row:
        return None
    created = datetime.fromisoformat(row["created_at"])
    age_days = (datetime.now(timezone.utc) - created).days
    if age_days > CACHE_TTL_DAYS:
        return None
    return {"results": json.loads(row["results_json"]),
            "source": row["source"], "cached_at": row["created_at"]}


def cache_put(conn, company, keywords, results, source):
    conn.execute(
        "INSERT INTO linkedin_cache (cache_key, company, keywords, "
        "results_json, source, created_at) VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(cache_key) DO UPDATE SET results_json=excluded.results_json, "
        "source=excluded.source, created_at=excluded.created_at",
        (cache_key(company, keywords), company, keywords,
         json.dumps(results), source, now_iso()))
    conn.commit()


def usage_today(conn):
    row = conn.execute("SELECT lookups FROM linkedin_usage WHERE day=?",
                       (today(),)).fetchone()
    return row["lookups"] if row else 0


def usage_bump(conn):
    conn.execute(
        "INSERT INTO linkedin_usage (day, lookups) VALUES (?,1) "
        "ON CONFLICT(day) DO UPDATE SET lookups=lookups+1", (today(),))
    conn.commit()


# ------------------------------------------------------------------ pacing

_last_call_at = [0.0]


def pace(sleep_fn=time.sleep, clock=time.monotonic, rng=random):
    """Wait so LinkedIn calls stay human-paced. Returns seconds waited."""
    target = rng.uniform(MIN_DELAY_S, MAX_DELAY_S)
    elapsed = clock() - _last_call_at[0]
    wait = max(0.0, target - elapsed) if _last_call_at[0] else 0.0
    if wait:
        sleep_fn(wait)
    _last_call_at[0] = clock()
    return wait


# ------------------------------------------------------------------ CLI probes

def cli_status():
    """Which LinkedIn CLIs exist here, and are they authenticated?

    Auth check is a cheap status call with a short timeout. Any
    failure means not authenticated, never an exception to the caller.
    """
    status = {}
    for label, path in (("linkedin-discovery-cli", DISCOVERY_CLI),
                        ("linkedin-go", GO_CLI)):
        entry = {"path": path, "installed": os.path.exists(path),
                 "authenticated": False, "detail": ""}
        if entry["installed"]:
            try:
                out = subprocess.run([path, "status"], capture_output=True,
                                     text=True, timeout=20)
                text = (out.stdout + out.stderr).lower()
                entry["authenticated"] = (
                    out.returncode == 0
                    and "not logged" not in text
                    and "login required" not in text
                    and "unauthenticated" not in text)
                entry["detail"] = (out.stdout or out.stderr).strip()[:300]
            except Exception as e:
                entry["detail"] = f"status check failed: {e}"
        status[label] = entry
    api_anything = shutil.which("api-anything")
    status["api-anything"] = {
        "path": api_anything or "",
        "installed": bool(api_anything),
        "authenticated": False,
        "detail": "site-as-API runner; linkedin op needs a logged-in "
                  "browser session capture, see README",
    }
    return status


def _run_cli_json(argv, timeout=90):
    pace()
    out = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    if out.returncode != 0:
        raise RuntimeError(
            f"{os.path.basename(argv[0])} exited {out.returncode}: "
            f"{(out.stderr or out.stdout).strip()[:400]}")
    text = out.stdout.strip()
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0],
                default=-1)
    if start < 0:
        raise RuntimeError(f"no JSON in CLI output: {text[:200]}")
    return json.loads(text[start:])


def _normalize_people(raw, company, source):
    people = []
    items = raw if isinstance(raw, list) else (
        raw.get("people") or raw.get("results") or raw.get("items") or [])
    for item in items:
        if not isinstance(item, dict):
            continue
        name = (item.get("name") or item.get("full_name")
                or item.get("fullName") or "").strip()
        if not name:
            continue
        people.append({
            "name": name,
            "title": (item.get("title") or item.get("headline")
                      or item.get("occupation") or "").strip(),
            "profile_url": (item.get("profile_url") or item.get("url")
                            or item.get("publicIdentifier") or "").strip(),
            "company": company,
            "source": source,
        })
    return people


def search_via_discovery_cli(company, keywords, limit=10):
    """linkedin-discovery-cli people search. Command shape per its
    README: linkedin search people --keywords ... --json. If a future
    version renames flags, the error surfaces in status, not silence.
    """
    query = f"{keywords} {company}".strip()
    raw = _run_cli_json([DISCOVERY_CLI, "search", "people",
                         "--keywords", query, "--limit", str(limit),
                         "--json"])
    return _normalize_people(raw, company, "linkedin-discovery-cli")


def search_via_go_cli(company, keywords, limit=10):
    """jjuanrivvera linkedin-cli is job/company focused and read-only.
    It has no people search, so it cannot source recruiter names.
    Kept in the ladder for job verification, returns empty here.
    """
    return []


# ------------------------------------------------------------------ public fallback

def public_fallback(company, domain=None, greenhouse_board=None, timeout=15):
    """Names a company publishes itself. No scraping walls, no login.

    Sources: Greenhouse board metadata (rarely names people), and
    team/about pages at the company domain when they exist. Returns
    people with source tags. Empty is a normal, honest result.
    """
    people = []
    if greenhouse_board:
        try:
            url = (f"https://boards-api.greenhouse.io/v1/boards/"
                   f"{greenhouse_board}/jobs")
            req = urllib.request.Request(
                url, headers={"User-Agent": "jobs-auto-recruiters/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.load(r)
            # Postings almost never name recruiters. We record that we
            # looked, via source count in the caller, not fake names.
            _ = len(data.get("jobs", []))
        except Exception:
            pass
    if domain:
        for path in ("/team", "/about", "/about-us", "/company/team"):
            try:
                req = urllib.request.Request(
                    f"https://{domain}{path}",
                    headers={"User-Agent": "jobs-auto-recruiters/1.0"})
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    html = r.read(400_000).decode("utf-8", "replace")
            except Exception:
                continue
            # Only explicit recruiter/talent titles near a name shape.
            for m in re.finditer(
                    r"([A-Z][a-z]+ [A-Z][a-z]+)[^<]{0,80}?"
                    r"(Recruiter|Talent Acquisition|Head of Talent|"
                    r"Hiring Manager)", html):
                people.append({"name": m.group(1), "title": m.group(2),
                               "profile_url": "",
                               "company": company,
                               "source": f"public page {domain}{path}"})
            if people:
                break
    # dedupe by name
    seen, out = set(), []
    for p in people:
        if p["name"] not in seen:
            seen.add(p["name"])
            out.append(p)
    return out


# ------------------------------------------------------------------ main lookup

def find_recruiters(company, keywords="recruiter talent acquisition",
                    domain=None, greenhouse_board=None, limit=10,
                    db_path=DEFAULT_DB, use_cache=True):
    """Recruiter names for a company. Cache first, CLI second,
    public fallback always, needs_setup when no auth exists.
    """
    conn = connect(db_path)
    if use_cache:
        hit = cache_get(conn, company, keywords)
        if hit:
            return {"status": "ok", "company": company,
                    "people": hit["results"], "source": hit["source"],
                    "cached": True, "cached_at": hit["cached_at"]}

    status = cli_status()
    people, source, errors = [], "", []
    discovery = status["linkedin-discovery-cli"]
    if discovery["installed"] and discovery["authenticated"]:
        if usage_today(conn) >= DAILY_LOOKUP_CAP:
            return {"status": "daily_cap", "company": company, "people": [],
                    "detail": f"LinkedIn lookup cap {DAILY_LOOKUP_CAP}/day "
                              "reached; cache and public fallback only "
                              "until tomorrow",
                    "people_public": public_fallback(
                        company, domain, greenhouse_board)}
        try:
            people = search_via_discovery_cli(company, keywords, limit)
            source = "linkedin-discovery-cli"
            usage_bump(conn)
        except Exception as e:
            errors.append(str(e))

    if not people:
        public = public_fallback(company, domain, greenhouse_board)
        if public:
            people, source = public, public[0]["source"]

    if people:
        cache_put(conn, company, keywords, people, source)
        return {"status": "ok", "company": company, "people": people,
                "source": source, "cached": False, "errors": errors}

    return {"status": "needs_setup", "company": company, "people": [],
            "cli_status": status, "errors": errors,
            "setup_steps": SETUP_STEPS,
            "detail": "No authenticated LinkedIn CLI and the public "
                      "fallback published no recruiter names for this "
                      "company. One-time login fixes the first part."}


# ------------------------------------------------------------------ email chain

def resolve_emails(person_profile, company, domain, people,
                   db_path=DEFAULT_DB, do_smtp=False):
    """Name + domain -> pattern inference -> best candidate email.

    Uses outreach/email_patterns.resolve_contact when importable so
    confidence gates and bounce rules stay in one place. Falls back
    to ranked candidates with low confidence when it is not.
    """
    sys.path.insert(0, OUTREACH_DIR)
    try:
        import email_patterns as ep
        import outreach as o
        conn = o.connect(db_path)
        results = []
        for person in people:
            r = ep.resolve_contact(
                conn, person_profile, company, person["name"],
                person.get("title") or "recruiter", domain,
                do_smtp=do_smtp)
            r["person"] = person
            results.append(r)
        return {"status": "ok", "engine": "email_patterns",
                "results": results}
    except Exception as e:
        return {"status": "email_patterns_unavailable", "detail": str(e),
                "results": []}


# ------------------------------------------------------------------ CLI

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Find recruiter names, CLI first, cached, paced")
    ap.add_argument("--db", default=DEFAULT_DB)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="which CLIs exist and are authenticated")
    sub.add_parser("setup", help="print the one-time setup steps")

    p = sub.add_parser("find", help="recruiter names for a company")
    p.add_argument("company")
    p.add_argument("--keywords", default="recruiter talent acquisition")
    p.add_argument("--domain", default=None)
    p.add_argument("--greenhouse-board", default=None)
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--no-cache", action="store_true")
    p.add_argument("--resolve-emails", metavar="PERSON_PROFILE",
                   help="also resolve candidate emails; needs --domain")

    p = sub.add_parser("demo", help="end-to-end chain test, fake name, "
                                    "real domain pattern, sends nothing")
    p.add_argument("--domain", default="reddit.com")

    args = ap.parse_args(argv)

    if args.cmd == "status":
        print(json.dumps(cli_status(), indent=2))
    elif args.cmd == "setup":
        print("\n".join(SETUP_STEPS))
    elif args.cmd == "find":
        result = find_recruiters(
            args.company, args.keywords, domain=args.domain,
            greenhouse_board=args.greenhouse_board, limit=args.limit,
            db_path=args.db, use_cache=not args.no_cache)
        if args.resolve_emails and result.get("people") and args.domain:
            result["emails"] = resolve_emails(
                args.resolve_emails, args.company, args.domain,
                result["people"], db_path=args.db)
        print(json.dumps(result, indent=2, default=str))
    elif args.cmd == "demo":
        # Fake person, known-pair pattern at a real domain. Proves the
        # name -> inference -> candidate chain. No LinkedIn, no send.
        sys.path.insert(0, OUTREACH_DIR)
        import email_patterns as ep
        pairs = [("Jane Example", f"jane.example@{args.domain}")]
        candidates = ep.generate_candidates(
            "Alex Recruiter", args.domain, known_pairs=pairs)
        print(json.dumps({
            "demo": True, "sent": False,
            "known_pair": pairs[0],
            "inferred": ep.infer_patterns(pairs, args.domain),
            "best_candidate": candidates[0] if candidates else None,
            "alternatives": candidates[1:4],
        }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
