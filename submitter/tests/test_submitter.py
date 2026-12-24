#!/usr/bin/env python3
"""Offline tests: code extraction, response classification, URL parsing, mapping."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import greenhouse
from accounts import extract_code, find_code_via_gmail, consent_ok

assert extract_code("Your verification code is 482913. It expires in 10 minutes.") == "482913"
assert extract_code("Use OTP 7712 to confirm your account.") == "7712"
assert extract_code("Order 123456 confirmed, thanks!") == "123456"
assert extract_code("No numbers here.") is None
assert extract_code("") is None

r = find_code_via_gmail("myworkday.com")
assert r["status"] == "needs_human" and "newer_than:10m" in r["queries"][0]
r = find_code_via_gmail("greenhouse.io", gmail_search=lambda q: ["Your security code: 905214"])
assert r["status"] == "code_found" and r["code"] == "905214"

assert greenhouse.parse_job_url("https://job-boards.greenhouse.io/reddit/jobs/8147559") == ("reddit", "8147559")
assert greenhouse.parse_job_url("greenhouse:affirm:8032173003") == ("affirm", "8032173003")

assert greenhouse.classify_response(200, "Thank you for applying!") == "submitted"
assert greenhouse.classify_response(403, "Please complete the recaptcha") == "blocked_captcha"
assert greenhouse.classify_response(422, "Email is required") == "validation_error"
assert greenhouse.classify_response(200, "<html>mystery</html>") == "needs_human"
assert greenhouse.classify_response(429, "slow down") == "blocked_captcha"

assert consent_ok({"auto_submit": True, "consent_recorded_date": "2026-12-23"})
assert not consent_ok({"auto_submit": False, "consent_recorded_date": "2026-12-23"})
assert not consent_ok({"auto_submit": True, "consent_recorded_date": None})

# Mapping against a synthetic form mirroring the live Reddit schema shape.
form = {"questions": [
    {"label": "First Name", "required": True, "fields": [{"name": "first_name", "type": "input_text", "values": []}]},
    {"label": "Resume/CV", "required": True, "fields": [{"name": "resume", "type": "input_file", "values": []}]},
    {"label": "Are you currently authorized to work in the U.S.?", "required": True,
     "fields": [{"name": "question_1", "type": "multi_value_single_select", "values": ["Yes", "No"]}]},
    {"label": "Do you require immigration sponsorship?", "required": True,
     "fields": [{"name": "question_2", "type": "multi_value_single_select", "values": ["Yes", "No"]}]},
    {"label": "Why do you want this job?", "required": True,
     "fields": [{"name": "question_3", "type": "textarea", "values": []}]},
], "demographic": [
    {"id": 431, "label": "Transgender experience?", "required": True,
     "options": [{"id": 1, "label": "Yes"}, {"id": 2, "label": "I don't wish to answer"}]},
]}
profile = {"name": "EXAMPLE Friend", "email": "e@example.com", "phone": "555",
           "work_auth": "Authorized to work in the US", "sponsorship_needed": True,
           "resume_path": "profiles/EXAMPLE-resume.pdf"}
fields, files, unmapped, notes = greenhouse.map_fields(form, profile)
assert fields["first_name"] == "EXAMPLE" and fields["question_1"] == "Yes"
assert fields["question_2"] == "Yes" and files["resume"].endswith(".pdf")
assert fields["demographic_answer_431"] == "2"
assert unmapped == ["Why do you want this job?"], unmapped
print("all tests passed")
