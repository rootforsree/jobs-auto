#!/usr/bin/env python3
"""SmartRecruiters adapter: public listings + form structure + dry-run mapping.

Listings: GET https://api.smartrecruiters.com/v1/companies/{identifier}/postings
(no key; limit max 100, page with offset, totalFound says how many).
The list response carries no description and no posting URL; the
detail call GET .../postings/{id} adds jobAd sections, postingUrl
and applyUrl. Verified live 2026-12-23: Freshworks 116, EVERSANA1
202, IFS1 229, NBCUniversal3 425, SmartRecruiters 1. Caution:
identifiers are exact and some famous names answer with zero, also
verified live 2026-12-23: Visa, Bosch, Ubisoft and IKEA each
returned totalFound 0, so a board only joins the scan list after a
live count above zero. The posting URL needs only the numeric id
(jobs.smartrecruiters.com/{identifier}/{id} returned 200 live; the
title slug after the id is cosmetic).
Form: the hosted one-click apply page (postingUrl plus ?oga=true,
which is the applyUrl the detail call returns) sits behind a
DataDome device check. Verified live 2026-12-23: plain HTTP GET of a
Freshworks applyUrl returned 403 with a DataDome challenge page
(captcha-delivery.com), while the posting page itself returned 200.
Per ats_map.md there is no form captcha and no account wall once a
real browser clears DataDome, and the form is shadow-DOM. The
documented Application API (configuration, POST candidates) is keyed
for customers and partners; the configuration path on the public
API host returned 404 live, so no public form schema exists.
This module never solves captchas and never submits in dry-run.
"""
import html, json, re, sys, urllib.error, urllib.request

UA = {"User-Agent": "jobs-auto/0.1 (applicant agent, consent recorded)"}

def _get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()

def _strip_html(text):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()

def fetch_listings(identifier, page_size=100, max_pages=20):
    jobs, offset = [], 0
    for _ in range(max_pages):
        url = (f"https://api.smartrecruiters.com/v1/companies/{identifier}"
               f"/postings?limit={page_size}&offset={offset}")
        data = json.loads(_get(url))
        page = data.get("content", [])
        jobs += page
        offset += len(page)
        if not page or offset >= (data.get("totalFound") or 0):
            break
    return [normalize(j, identifier) for j in jobs]

def normalize(j, identifier):
    loc = j.get("location") or {}
    location = loc.get("fullLocation") or ", ".join(
        p for p in (loc.get("city"), loc.get("region"), loc.get("country")) if p)
    if loc.get("remote") and "remote" not in location.lower():
        location = "Remote" + (f", {location}" if location else "")
    url = j.get("postingUrl") or f"https://jobs.smartrecruiters.com/{identifier}/{j['id']}"
    sections = ((j.get("jobAd") or {}).get("sections") or {})
    description = " ".join(_strip_html((s or {}).get("text")) for s in sections.values())
    return {
        "source": "smartrecruiters", "company": identifier,
        "job_id": f"smartrecruiters:{identifier}:{j['id']}",
        "posting_id": str(j["id"]), "uuid": j.get("uuid"),
        "ref_number": j.get("refNumber"),
        "title": j.get("name"), "location": location,
        "department": (j.get("department") or {}).get("label"),
        "function": (j.get("function") or {}).get("label"),
        "employment_type": (j.get("typeOfEmployment") or {}).get("label"),
        "experience_level": (j.get("experienceLevel") or {}).get("label"),
        "workplace_type": ("remote" if loc.get("remote")
                           else "hybrid" if loc.get("hybrid") else None),
        "is_remote": bool(loc.get("remote")),
        "url": url, "apply_url": j.get("applyUrl") or url + "?oga=true",
        "description_plain": description.strip(),
        "compensation": j.get("compensation"),
        "published_at": j.get("releasedDate"),
    }

def fetch_job_detail(identifier, posting_id):
    """Public detail JSON: jobAd sections, postingUrl, applyUrl.
    Carries no application form schema; verified live 2026-12-23."""
    url = (f"https://api.smartrecruiters.com/v1/companies/{identifier}"
           f"/postings/{posting_id}")
    return normalize(json.loads(_get(url)), identifier)

# Standard fields on the hosted one-click apply form. Screening
# questions are employer-set and only readable in the browser form.
STANDARD_FIELDS = [
    {"path": "firstName", "label": "First name", "type": "String", "required": True},
    {"path": "lastName", "label": "Last name", "type": "String", "required": True},
    {"path": "email", "label": "Email", "type": "Email", "required": True},
    {"path": "phoneNumber", "label": "Phone", "type": "Phone", "required": False},
    {"path": "resume", "label": "Resume/CV", "type": "File", "required": False},
    {"path": "linkedin", "label": "LinkedIn profile", "type": "SocialLink", "required": False},
    {"path": "message", "label": "Message to hiring team", "type": "Text", "required": False},
]

def fetch_form_structure(job):
    """Probe the apply URL and report the gate honestly. Plain HTTP
    gets the DataDome challenge (403, captcha-delivery.com) instead
    of the form, so fields and screening questions must be read in
    a real browser session at apply time."""
    gate, status = None, None
    try:
        page = _get(job["apply_url"]).decode("utf-8", "ignore")
        status = 200
        if "captcha-delivery.com" in page:
            gate = "datadome_device_check"
    except urllib.error.HTTPError as e:
        status = e.code
        body = e.read().decode("utf-8", "ignore")
        if "captcha-delivery.com" in body:
            gate = "datadome_device_check"
    return {
        "standard_fields": STANDARD_FIELDS,
        "custom_questions": "unknown_until_browser_reads_form",
        "captcha": None,
        "bot_gate": gate or "datadome_device_check_expected",
        "apply_url_http_status_plain_http": status,
        "shadow_dom_form": True,
        "account_required": False,
        "email_otp": False,
    }

def map_profile(profile, job, form):
    first, _, last = (profile.get("name") or "").partition(" ")
    return {
        "status": "ready_to_submit_dry_run",
        "person": profile.get("name"), "company": job["company"],
        "title": job["title"], "url": job["apply_url"],
        "job_id": job["job_id"], "source": "smartrecruiters",
        "auto_submit": bool(profile.get("auto_submit")),
        "consent_recorded_date": profile.get("consent_recorded_date"),
        "form_fields": {
            "firstName": first or None, "lastName": last or None,
            "email": profile.get("email"), "phoneNumber": profile.get("phone"),
            "linkedin": profile.get("linkedin_url"),
            "resume_path": profile.get("tailored_resume_path") or profile.get("resume_path"),
            "message": None,
        },
        "unmapped_custom_questions": form["custom_questions"],
        "blockers": ["datadome_check_requires_real_browser",
                     "custom_questions_read_in_browser"],
        "submitter_notes": "Real headed browser opens apply_url, clears the "
                           "DataDome device check in that session, enumerates "
                           "the shadow-DOM form questions, fills from profile "
                           "+ answer bank, uploads resume, submits once, "
                           "confirm confirmation page, update tracker. A "
                           "DataDome block means stop, do not retry rapidly.",
    }

def submit(packet, really=False):
    """Real submit path. Guarded: consent + really, browser only."""
    if not really:
        return {"submitted": False, "reason": "dry_run"}
    if not (packet.get("auto_submit") and packet.get("consent_recorded_date")):
        return {"submitted": False, "reason": "no_recorded_consent"}
    raise NotImplementedError(
        "SmartRecruiters submission runs in the real browser session "
        "(DataDome device check plus shadow-DOM one-click form). The "
        "documented Application API needs a customer or partner key "
        "with candidate_applications_manage scope; applicants have none.")

if __name__ == "__main__":
    identifier = sys.argv[1] if len(sys.argv) > 1 else "Freshworks"
    jobs = fetch_listings(identifier)
    print(f"{identifier}: {len(jobs)} listings")
    if jobs:
        form = fetch_form_structure(jobs[0])
        print(json.dumps({"first_job": jobs[0]["title"], "form": form}, indent=2)[:2000])
