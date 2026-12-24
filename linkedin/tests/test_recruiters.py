#!/usr/bin/env python3
"""Offline tests for recruiters.py. No LinkedIn, no network, no send."""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import recruiters as r

fails = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


with tempfile.TemporaryDirectory() as td:
    db = os.path.join(td, "outreach.db")
    conn = r.connect(db)

    # cache round trip
    people = [{"name": "Alex Recruiter", "title": "Recruiter",
               "profile_url": "https://www.linkedin.com/in/example",
               "company": "Reddit", "source": "test"}]
    r.cache_put(conn, "Reddit", "recruiter", people, "test")
    hit = r.cache_get(conn, "reddit", "Recruiter")
    check("cache hit case-insensitive", hit and hit["results"] == people)
    check("cache miss other company",
          r.cache_get(conn, "Stripe", "recruiter") is None)

    # find_recruiters serves cache without touching LinkedIn
    out = r.find_recruiters("Reddit", "recruiter", db_path=db)
    check("find uses cache", out["status"] == "ok" and out["cached"])

    # daily usage counter
    check("usage starts 0", r.usage_today(conn) == 0)
    r.usage_bump(conn)
    check("usage bumps", r.usage_today(conn) == 1)

    # pacing math with fake clock, no real sleep
    r._last_call_at[0] = 100.0
    waited = []
    w = r.pace(sleep_fn=waited.append, clock=lambda: 101.0,
               rng=type("R", (), {"uniform": staticmethod(lambda a, b: 6.0)})())
    check("pace waits to floor", w == 5.0 and waited == [5.0])

    # people normalization shapes
    raw = {"people": [{"full_name": "Sam Talent", "headline": "Recruiter",
                       "url": "https://www.linkedin.com/in/sam"},
                      {"name": "", "title": "skip me"}]}
    norm = r._normalize_people(raw, "Reddit", "test")
    check("normalize people", len(norm) == 1 and norm[0]["name"] == "Sam Talent")

    # cli_status shape, nothing installed in a fresh checkout is fine
    status = r.cli_status()
    check("status keys", set(status) == {"linkedin-discovery-cli",
                                         "linkedin-go", "api-anything"})

    # setup steps mention cookies staying local
    check("setup steps honest", any("never in chat" in s
                                    for s in r.SETUP_STEPS))

print(json.dumps({"failed": fails}))
sys.exit(1 if fails else 0)
