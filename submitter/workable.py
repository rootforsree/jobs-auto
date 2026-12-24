#!/usr/bin/env python3
"""Workable adapter: public listings + form structure + dry-run mapping.

Listings: GET https://apply.workable.com/api/v1/widget/accounts/{slug}
(no key; add ?details=true for the HTML description). Verified live
2026-12-23: payabli 12, datavisor-jobs 27, koothjobs 23, cathexis 20,
jiffyshirts 7, huggingface 7, prosync 93, raydar 875, pavago 2626.
The /api/v3/accounts/{slug}/jobs path in ats_map.md returned 404 live;
the widget API above is the one that answers. Job detail (still no
form schema): GET /api/v2/accounts/{slug}/jobs/{shortcode}, verified
live 2026-12-23. Its /application_form, /questions and /apply
sub-paths all returned 404, so per-job questions are not public.
Form: apply.workable.com/{slug}/j/{shortcode}/apply is a JS SPA shell
(about 7.5 KB of HTML, no field names in it). The shell embeds a
Cloudflare Turnstile widget site key (verified live 2026-12-23 on a
Payabli posting; the embedded feature flags had recaptcha off), so
submission is gated by Turnstile and must run in a real browser
session that earns the token. No account wall, no email OTP.
This module never solves captchas and never submits in dry-run.
"""
import html, json, re, sys, urllib.request

UA = {"User-Agent": "jobs-auto/0.1 (applicant agent, consent recorded)"}

def _get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()

def _strip_html(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()

def fetch_listings(slug, details=True):
    url = f"https://apply.workable.com/api/v1/widget/accounts/{slug}"
    if details:
        url += "?details=true"
    data = json.loads(_get(url))
    return [normalize(j, slug) for j in data.get("jobs", [])]

def normalize(j, slug):
    parts = [j.get("city"), j.get("state"), j.get("country")]
    location = ", ".join(p for p in parts if p)
    if j.get("telecommuting"):
        location = "Remote" + (f", {location}" if location else "")
    shortcode = j["shortcode"]
    return {
        "source": "workable", "company": slug,
        "job_id": f"workable:{slug}:{shortcode}", "shortcode": shortcode,
        "title": j.get("title"), "location": location,
        "locations": j.get("locations") or [],
        "department": j.get("department"), "function": j.get("function"),
        "employment_type": j.get("employment_type"),
        "workplace_type": "remote" if j.get("telecommuting") else None,
        "is_remote": bool(j.get("telecommuting")),
        "url": f"https://apply.workable.com/{slug}/j/{shortcode}",
        "apply_url": f"https://apply.workable.com/{slug}/j/{shortcode}/apply",
        "description_plain": _strip_html(j.get("description")),
        "experience": j.get("experience"), "education": j.get("education"),
        "published_on": j.get("published_on"), "created_at": j.get("created_at"),
    }

def fetch_job_detail(slug, shortcode):
    """Public detail JSON (description, requirements, benefits).
    Carries no application form schema; verified live 2026-12-23."""
    url = f"https://apply.workable.com/api/v2/accounts/{slug}/jobs/{shortcode}"
    return json.loads(_get(url))

# Standard candidate fields on the hosted Workable form. Which of the
# optional ones show, and every custom question, is employer-set and
# only readable in the browser SPA at apply time.
STANDARD_FIELDS = [
    {"path": "firstname", "label": "First name", "type": "String", "required": True},
    {"path": "lastname", "label": "Last name", "type": "String", "required": True},
    {"path": "email", "label": "Email", "type": "Email", "required": True},
    {"path": "phone", "label": "Phone", "type": "Phone", "required": False},
    {"path": "resume", "label": "Resume", "type": "File", "required": False},
    {"path": "cover_letter", "label": "Cover letter", "type": "File", "required": False},
    {"path": "summary", "label": "Summary", "type": "Text", "required": False},
    {"path": "linkedin_url", "label": "LinkedIn profile", "type": "SocialLink", "required": False},
]

def fetch_form_structure(job):
    """Fetch the apply page shell and report what is public: the
    Turnstile gate and the account/job meta. Field names and custom
    questions live in the SPA bundle and its runtime calls, not in
    the shell HTML, so the browser driver enumerates labels live."""
    page = _get(job["apply_url"]).decode("utf-8", "ignore")
    meta = dict(re.findall(r'<meta name="(account|job|subdomain)" content="([^"]*)"', page))
    return {
        "standard_fields": STANDARD_FIELDS,
        "custom_questions": "unknown_until_browser_reads_spa",
        "captcha": "cloudflare_turnstile" if "turnstileWidgetSiteKey" in page else None,
        "resume_max_mb": 5,
        "account_required": False,
        "email_otp": False,
        "page_meta": meta,
    }

def map_profile(profile, job, form):
    first, _, last = (profile.get("name") or "").partition(" ")
    return {
        "status": "ready_to_submit_dry_run",
        "person": profile.get("name"), "company": job["company"],
        "title": job["title"], "url": job["apply_url"],
        "job_id": job["job_id"], "source": "workable",
        "auto_submit": bool(profile.get("auto_submit")),
        "consent_recorded_date": profile.get("consent_recorded_date"),
        "form_fields": {
            "firstname": first or None, "lastname": last or None,
            "email": profile.get("email"), "phone": profile.get("phone"),
            "linkedin_url": profile.get("linkedin_url"),
            "resume_path": profile.get("tailored_resume_path") or profile.get("resume_path"),
            "cover_letter_path": profile.get("cover_letter_path"),
            "summary": None,
        },
        "unmapped_custom_questions": form["custom_questions"],
        "blockers": (["turnstile_token_required_from_browser"] if form["captcha"] else [])
                    + ["custom_questions_read_in_browser"],
        "submitter_notes": "Real browser opens apply_url, enumerates questions, "
                           "fills from profile + answer bank, uploads resume "
                           "(5 MB cap), Turnstile passes in that session, "
                           "submit once, confirm thank-you page, update tracker.",
    }

def submit(packet, captcha_token=None, really=False):
    """Real submit path. Guarded: consent + really + browser Turnstile token."""
    if not really:
        return {"submitted": False, "reason": "dry_run"}
    if not (packet.get("auto_submit") and packet.get("consent_recorded_date")):
        return {"submitted": False, "reason": "no_recorded_consent"}
    if not captcha_token:
        return {"submitted": False, "reason": "turnstile_token_missing_browser_must_supply"}
    raise NotImplementedError(
        "Workable submission runs in the real browser session that earned "
        "the Turnstile token (SPA form, token bound to that session). "
        "Headless replay of a token from another session gets flagged.")

if __name__ == "__main__":
    slug = sys.argv[1] if len(sys.argv) > 1 else "payabli"
    jobs = fetch_listings(slug)
    print(f"{slug}: {len(jobs)} listings")
    if jobs:
        form = fetch_form_structure(jobs[0])
        print(json.dumps({"first_job": jobs[0]["title"], "form": form}, indent=2)[:2000])
