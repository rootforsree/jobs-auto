#!/usr/bin/env python3
"""Offline tests for the universal ANY layer. Run: python3 tests/test_universal.py"""
import json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "profiles"))
sys.path.insert(0, os.path.join(ROOT, "submitter"))
from profile_schema import migrate, auth_for, validate
import generic, base

fails = []
def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)

# v1 US immigrant migrates
v1 = {"name": "A B", "email": "a@b.c", "location": "Austin, TX",
      "locations": ["remote us"], "target_roles": ["frontend engineer"],
      "sponsorship_needed": True, "visa_status": "stem_opt",
      "work_auth": "STEM OPT", "auto_submit": False}
v2 = migrate(v1)
check("v1->v2 version", v2["schema_version"] == 2)
check("v1->v2 country US", v2["country_of_residence"] == "US")
check("v1->v2 auth stem_opt", auth_for(v2, "US")["status"] == "stem_opt")
check("v1 fields preserved", v2["target_roles"] == ["frontend engineer"])
check("migrate idempotent", migrate(v2) == v2)
check("unknown country needs ask", auth_for(v2, "DE")["status"] == "unknown")

# citizen at home, zero immigration fields
citizen = migrate({"name": "C D", "email": "c@d.e",
                   "target_roles": ["nurse"], "citizenships": ["GB"],
                   "country_of_residence": "GB", "target_countries": ["GB"]})
check("citizen authorized home", auth_for(citizen, "GB")["authorized"])
check("citizen no sponsorship", not auth_for(citizen, "GB")["sponsorship_needed"])
check("citizen validates", validate(citizen) == [])

# country packs
for code in ["US", "IN", "GB", "CA", "DE", "AU", "AE", "SG"]:
    pack = json.load(open(os.path.join(ROOT, "data", "countries", code + ".json")))
    check(f"pack {code} complete", all(k in pack for k in
          ("job_boards", "ats_presence", "visa_routes",
           "sponsorship_signal_phrases", "resume_conventions", "currency")))
us = json.load(open(os.path.join(ROOT, "data", "countries", "US.json")))
check("US pack references H1B/OPT data", "data/h1b_sponsors.json" in us["data_files"])

# ATS detection
cases = {
    "https://job-boards.greenhouse.io/reddit/jobs/1": "greenhouse",
    "https://jobs.lever.co/palantir/abc/apply": "lever",
    "https://jobs.ashbyhq.com/ramp/abc": "ashby",
    "https://acme.wd5.myworkdayjobs.com/careers/job/1": "workday",
    "https://jobs.smartrecruiters.com/Freshworks/1": "smartrecruiters",
    "https://apply.workable.com/huggingface/j/ABC/": "workable",
    "https://jobs.jobvite.com/acme/job/1": "jobvite",
    "https://acme.icims.com/jobs/1": "icims",
    "https://acme.taleo.net/careersection/1": "taleo",
    "https://acme.bamboohr.com/careers/1": "bamboohr",
    "https://acme.recruitee.com/o/role": "recruitee",
    "https://acme.jobs.personio.de/job/1": "personio",
    "https://acme.teamtailor.com/jobs/1": "teamtailor",
    "https://www.linkedin.com/jobs/view/1": "linkedin",
    "https://www.indeed.com/viewjob?jk=1": "indeed",
    "https://example.com/careers/1": "custom",
}
for url, want in cases.items():
    check(f"detect {want}", generic.detect_ats(url) == want)

# form extraction + mapping on synthetic HTML
html = """<html><head><title>Engineer at Acme</title></head><body>
<form action="/apply" method="post">
<label for="fn">First name</label><input id="fn" name="first_name" required>
<input name="email" type="email" required>
<input name="phone" type="tel">
<select name="sponsorship" required><option value="">Pick</option>
<option value="yes">Yes</option><option value="no">No</option></select>
<input name="resume" type="file" required>
<div class="g-recaptcha"></div></form></body></html>"""
parser = generic._FormParser(); parser.feed(html)
form = {"fields": parser.fields, "captcha": generic.detect_captcha(html)}
check("form fields extracted", len(form["fields"]) == 5)
check("captcha detected", form["captcha"] == "recaptcha")
mapped = generic.map_fields(form, v2)
check("fields mapped", mapped["mapped"].get("email") == "a@b.c")
check("sponsorship mapped Yes", mapped["mapped"].get("sponsorship") == "Yes")

# adapter contract availability
avail = base.available()
check("adapters importable", all(v is True for v in avail.values()))

print(f"\n{len(fails)} failures")
sys.exit(1 if fails else 0)
