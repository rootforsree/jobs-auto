#!/usr/bin/env python3
"""Ashby adapter: public listings + form structure + dry-run mapping.

Listings: GET https://api.ashbyhq.com/posting-api/job-board/{board}
(no key, compensation with includeCompensation=true). Verified live
2026-12-23: ramp board returned 178 jobs in one call.
Form: jobs.ashbyhq.com/{board}/{id}/application is a JS SPA. The form
definition (applicationFormDefinition) is NOT in the public API; it
needs the employer's authenticated API or the SPA's internal GraphQL
(/api/non-user-graphql). Submission is gated by invisible reCAPTCHA
plus Ashby spam protection (4 employer-chosen levels; strict can
reject real candidates). Headless bundled Chromium gets flagged as
possible spam; a real headed browser is the reliable route.
This module never solves captchas and never submits in dry-run.
"""
import json, sys, urllib.request

UA = {"User-Agent": "jobs-auto/0.1 (applicant agent, consent recorded)"}

def _get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()

def fetch_listings(board):
    url = f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true"
    data = json.loads(_get(url))
    return [normalize(j, board) for j in data.get("jobs", [])]

def normalize(j, board):
    return {
        "source": "ashby", "company": board, "job_id": f"ashby:{board}:{j['id']}",
        "title": j.get("title"), "location": j.get("location"),
        "team": j.get("team"), "department": j.get("department"),
        "employment_type": j.get("employmentType"),
        "workplace_type": j.get("workplaceType"), "is_remote": j.get("isRemote"),
        "url": j.get("jobUrl"), "apply_url": j.get("applyUrl"),
        "description_plain": j.get("descriptionPlain") or "",
        "compensation": j.get("compensation"),
        "published_at": j.get("publishedAt"),
    }

# Standard system fields present on nearly every Ashby form.
STANDARD_FIELDS = [
    {"path": "_systemfield_name", "label": "Name", "type": "String", "required": True},
    {"path": "_systemfield_email", "label": "Email", "type": "Email", "required": True},
    {"path": "_systemfield_resume", "label": "Resume", "type": "File", "required": False},
    {"path": "_systemfield_phone", "label": "Phone", "type": "Phone", "required": False},
    {"path": "_systemfield_linkedin", "label": "LinkedIn Profile", "type": "SocialLink", "required": False},
]

def fetch_form_structure(job):
    """Public API has no form schema. Return standard fields + known gates.
    Per-job questions must be read in the browser (SPA GraphQL) at apply
    time; the browser driver enumerates labels before filling."""
    return {
        "standard_fields": STANDARD_FIELDS,
        "custom_questions": "unknown_until_browser_reads_spa",
        "captcha": "recaptcha_invisible",
        "spam_protection": "employer_level_strict_to_none",
        "resume_parse_autofill": True,
        "resume_max_mb": 50,
        "account_required": False,
        "email_otp": False,
        "repeat_application_limits": "employer_configured_by_email",
    }

def map_profile(profile, job, form):
    return {
        "status": "ready_to_submit_dry_run",
        "person": profile.get("name"), "company": job["company"],
        "title": job["title"], "url": job["apply_url"],
        "job_id": job["job_id"], "source": "ashby",
        "auto_submit": bool(profile.get("auto_submit")),
        "consent_recorded_date": profile.get("consent_recorded_date"),
        "form_fields": {
            "_systemfield_name": profile.get("name"),
            "_systemfield_email": profile.get("email"),
            "_systemfield_phone": profile.get("phone"),
            "_systemfield_linkedin": profile.get("linkedin_url"),
            "resume_path": profile.get("tailored_resume_path") or profile.get("resume_path"),
        },
        "unmapped_custom_questions": form["custom_questions"],
        "blockers": ["recaptcha_token_required_from_real_browser",
                     "spam_check_may_reject_headless",
                     "custom_questions_read_in_browser"],
        "submitter_notes": "Real headed browser opens apply_url, enumerates "
                           "questions, fills from profile + answer bank, uploads "
                           "resume, submits once. Flagged-as-spam means stop, "
                           "do not retry rapidly; log and move on.",
    }

def submit(packet, really=False):
    if not really:
        return {"submitted": False, "reason": "dry_run"}
    if not (packet.get("auto_submit") and packet.get("consent_recorded_date")):
        return {"submitted": False, "reason": "no_recorded_consent"}
    raise NotImplementedError(
        "Ashby submission runs in the real browser session (SPA GraphQL + "
        "reCAPTCHA + spam check). No headless API path exists for applicants; "
        "applicationForm.submit needs the employer's API key.")

if __name__ == "__main__":
    board = sys.argv[1] if len(sys.argv) > 1 else "ramp"
    jobs = fetch_listings(board)
    print(f"{board}: {len(jobs)} listings")
    if jobs:
        print(json.dumps({"first_job": jobs[0]["title"],
                          "form": fetch_form_structure(jobs[0])}, indent=2)[:2000])
