#!/usr/bin/env python3
"""Lever adapter: public listings + form structure + dry-run mapping.

Listings: GET https://api.lever.co/v0/postings/{site}?mode=json (no key).
Form: the hosted apply page is server-rendered HTML; field names and
question cards are parsed from it. Submission on the hosted form is
gated by hCaptcha (verified live 2026-12-23 on palantir board:
h-captcha-response field present). The documented POST API
(/v0/postings/{site}/{id}?key=...) needs the EMPLOYER's API key, which
an applicant never has. So real submission = browser fills the form,
captcha token comes from that browser session, then multipart POST.
This module never solves captchas and never submits in dry-run.
"""
import json, re, sys, urllib.request, urllib.parse

UA = {"User-Agent": "jobs-auto/0.1 (applicant agent, consent recorded)"}

def _get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()

def fetch_listings(site, eu=False, limit=100):
    host = "api.eu.lever.co" if eu else "api.lever.co"
    jobs, skip = [], 0
    while True:
        url = f"https://{host}/v0/postings/{site}?mode=json&limit={limit}&skip={skip}"
        page = json.loads(_get(url))
        jobs += page
        if len(page) < limit:
            break
        skip += limit
    return [normalize(j, site) for j in jobs]

def normalize(j, site):
    cats = j.get("categories") or {}
    return {
        "source": "lever", "company": site, "job_id": f"lever:{site}:{j['id']}",
        "title": j.get("text"), "location": cats.get("location"),
        "team": cats.get("team"), "commitment": cats.get("commitment"),
        "workplace_type": j.get("workplaceType"),
        "url": j.get("hostedUrl"), "apply_url": j.get("applyUrl"),
        "description_plain": j.get("descriptionPlain") or "",
        "salary_range": j.get("salaryRange"),
        "created_at_ms": j.get("createdAt"),
    }

def fetch_form_structure(apply_url):
    """Parse hosted apply page: standard fields + question cards + captcha."""
    html = _get(apply_url).decode("utf-8", "ignore")
    names = sorted(set(re.findall(r'name="([^"]+)"', html)))
    cards = sorted(set(re.findall(r'cards\[([0-9a-f-]{36})\]\[(field\d+)\]', html)))
    questions = {}
    for card_id, field in cards:
        questions.setdefault(card_id, []).append(field)
    return {
        "standard_fields": [n for n in names if not n.startswith("cards[")
                            and n not in ("twitter:card", "twitter:data1", "twitter:data2")],
        "question_cards": questions,
        "captcha": "hcaptcha" if "h-captcha-response" in names else None,
        "resume_field": "resume" if "resume" in names else None,
        "account_required": False,
        "email_otp": False,
    }

def map_profile(profile, job, form):
    """Dry-run field mapping in the same packet shape as Greenhouse queue."""
    return {
        "status": "ready_to_submit_dry_run",
        "person": profile.get("name"), "company": job["company"],
        "title": job["title"], "url": job["apply_url"],
        "job_id": job["job_id"], "source": "lever",
        "auto_submit": bool(profile.get("auto_submit")),
        "consent_recorded_date": profile.get("consent_recorded_date"),
        "form_fields": {
            "name": profile.get("name"), "email": profile.get("email"),
            "phone": profile.get("phone"), "location": profile.get("location"),
            "org": None, "urls[LinkedIn]": profile.get("linkedin_url"),
            "urls[GitHub]": profile.get("github_url"),
            "resume_path": profile.get("tailored_resume_path") or profile.get("resume_path"),
            "comments": None,
        },
        "unmapped_question_cards": form["question_cards"],
        "blockers": (["hcaptcha_token_required_from_browser"] if form["captcha"] else [])
                    + (["question_cards_need_answers"] if form["question_cards"] else []),
        "submitter_notes": "Browser fills apply_url, uploads resume (Lever parses "
                           "it and prefills), answers cards from profile answer bank, "
                           "captcha passes in the real browser session, submit, "
                           "confirm thank-you page, update tracker.",
    }

def submit(packet, captcha_token=None, really=False):
    """Real submit path. Guarded: consent + really + browser captcha token."""
    if not really:
        return {"submitted": False, "reason": "dry_run"}
    if not (packet.get("auto_submit") and packet.get("consent_recorded_date")):
        return {"submitted": False, "reason": "no_recorded_consent"}
    if not captcha_token:
        return {"submitted": False, "reason": "hcaptcha_token_missing_browser_must_supply"}
    raise NotImplementedError(
        "Multipart POST to apply_url with h-captcha-response is implemented "
        "by the browser driver, which owns the session that earned the token. "
        "Headless replay of a token from another session gets flagged.")

if __name__ == "__main__":
    site = sys.argv[1] if len(sys.argv) > 1 else "palantir"
    jobs = fetch_listings(site)
    print(f"{site}: {len(jobs)} listings")
    if jobs:
        form = fetch_form_structure(jobs[0]["apply_url"])
        print(json.dumps({"first_job": jobs[0]["title"], "form": form}, indent=2)[:2000])
