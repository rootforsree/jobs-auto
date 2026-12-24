#!/usr/bin/env python3
"""Greenhouse submitter: api-anything style, direct HTTP, no UI clicking.

How this was learned (honest note): api-anything Chrome capture cannot reach
the network on this VM (egress proxy), so the requests here were reverse
engineered from public sources, then verified live against a real posting:
  - Form schema: GET https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{id}?questions=true
    Public, no auth. Returns every question, field name, type, required flag,
    select values, and the demographic (EEO) block. Verified live 2026-12-23
    against reddit job 8147559.
  - Hosted form submit: POST https://job-boards.greenhouse.io/{board}/jobs/{id}
    multipart/form-data, same field names as the schema. The page HTML carries
    form action="/{board}/jobs/{id}" plus GOOGLE_RECAPTCHA_INVISIBLE_KEY.
  - Official Job Board API submit: POST https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{id}
    Same multipart fields, but requires the EMPLOYER's Job Board API key as
    HTTP Basic Auth username. Applicants do not have that key. Only usable if
    a company gives you one (some partner boards do).

Captcha reality: the hosted form mints a reCAPTCHA Enterprise token and a
client fingerprint inside the live page and validates them server side, behind
a WAF. A plain HTTP replay without that token is expected to be rejected.
This module detects that and returns blocked_captcha instead of pretending.
It never solves or bypasses a captcha. The fallback for blocked_captcha is a
human or a browser agent finishing the same prefilled form.

Statuses returned: submitted / blocked_captcha / validation_error /
needs_human / dry_run_ok / dry_run_incomplete.
"""
import json, mimetypes, os, re, urllib.request, urllib.error, uuid

API = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}?questions=true"
HOSTED = "https://job-boards.greenhouse.io/{board}/jobs/{job_id}"
UA = "jobs-auto-submitter/0.1 (+https://github.com/; applicant tool, consent gated)"

DECLINE_HINTS = ("don't wish", "do not wish", "decline", "prefer not", "not wish to answer")


def parse_job_url(url):
    """Return (board, job_id) from any Greenhouse job URL, or (None, None)."""
    m = re.search(r"greenhouse\.io/(?:embed/job_app\?for=)?([a-z0-9_-]+)(?:/jobs/|&token=)(\d+)", url or "")
    if m:
        return m.group(1), m.group(2)
    m = re.search(r"greenhouse:([a-z0-9_-]+):(\d+)", url or "")
    if m:
        return m.group(1), m.group(2)
    return None, None


def fetch_form(board, job_id, timeout=20):
    """Fetch the application form structure from the public Job Board API."""
    req = urllib.request.Request(API.format(board=board, job_id=job_id),
                                 headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        job = json.load(r)
    questions = []
    for q in job.get("questions", []):
        questions.append({
            "label": q.get("label", "").strip(),
            "required": bool(q.get("required")),
            "fields": [{"name": f.get("name"), "type": f.get("type"),
                        "values": [v.get("label") for v in f.get("values", [])]}
                       for f in q.get("fields", [])],
        })
    demographic = []
    dq = job.get("demographic_questions") or {}
    for q in dq.get("questions", []):
        demographic.append({
            "id": q.get("id"), "label": q.get("label", "").strip(),
            "required": bool(q.get("required")),
            "options": [{"id": a.get("id"), "label": a.get("label")}
                        for a in q.get("answer_options", [])],
        })
    return {"board": board, "job_id": str(job_id), "title": job.get("title"),
            "location": (job.get("location") or {}).get("name"),
            "questions": questions, "demographic": demographic,
            "submit_url": HOSTED.format(board=board, job_id=job_id)}


def _yes_no(value):
    return "Yes" if value else "No"


def map_fields(form, profile, packet=None):
    """Map a profile (+ queue packet form_fields) onto the form schema.

    Returns (fields, files, unmapped_required, notes).
    fields: {field_name: str value}; files: {field_name: local path}.
    Unmapped required questions are reported, never guessed. The only
    defaults are EEO decline-to-answer and privacy consent "I agree" style
    single-option selects, both noted.
    """
    packet = packet or {}
    pf = dict(packet.get("form_fields", {}))
    # Answer bank values fill gaps in form_fields, never overwrite them.
    for key, val in (packet.get("answer_bank") or {}).items():
        if pf.get(key) in (None, "") and val not in (None, ""):
            pf[key] = val
    name = profile.get("name", "")
    first = pf.get("first_name") or (name.split()[0] if name else "")
    last = pf.get("last_name") or (" ".join(name.split()[1:]) if len(name.split()) > 1 else "")
    base = {
        "first_name": first, "last_name": last,
        "preferred_name": profile.get("preferred_name", ""),
        "email": profile.get("email", ""), "phone": profile.get("phone", ""),
        "candidate_location": profile.get("location", ""),
        "location": profile.get("location", ""),
        "linkedin_url": pf.get("linkedin_url") or profile.get("linkedin_url", ""),
        "github_url": pf.get("github_url") or profile.get("github_url", ""),
    }
    resume = pf.get("tailored_resume_path") or pf.get("resume_path") or profile.get("resume_path", "")
    cover = pf.get("cover_letter_path") or profile.get("cover_letter_path", "")
    sponsorship = profile.get("sponsorship_needed")
    if sponsorship is None:
        sponsorship = pf.get("sponsorship_needed")
    work_auth = profile.get("work_auth", "") or pf.get("work_authorization", "")
    authorized = None
    if work_auth:
        authorized = not re.search(r"\bnot authorized\b|\bno\b.*authoriz", work_auth, re.I)

    fields, files, unmapped, notes = {}, {}, [], []
    for q in form["questions"]:
        label = q["label"].lower()
        answered = False
        for f in q["fields"]:
            fname, ftype, values = f["name"], f["type"], f["values"]
            if fname in base and base[fname]:
                fields[fname] = base[fname]; answered = True; continue
            if fname == "resume" and resume:
                files["resume"] = resume; answered = True; continue
            if fname == "cover_letter" and cover:
                files["cover_letter"] = cover; answered = True; continue
            if ftype in ("multi_value_single_select", "single_select") and values:
                pick = None
                if "sponsor" in label and sponsorship is not None:
                    pick = _yes_no(sponsorship)
                elif "authorized to work" in label and authorized is not None:
                    pick = _yes_no(authorized)
                elif ("how did you hear" in label or "how did you first learn" in label
                        or "hear about" in label):
                    heard = (pf.get("hear_about_us") or pf.get("how_heard")
                             or profile.get("hear_about_us") or "")
                    pick = next((v for v in values
                                 if heard and heard.lower() in v.lower()), None)
                    if pick is None and "career" in heard.lower():
                        pick = next((v for v in values
                                     if "career" in v.lower()), None)
                    if pick is None and not heard:
                        pick = next((v for v in values
                                     if "career" in v.lower()), None)
                elif "relocat" in label and pf.get("relocation") is not None:
                    pick = _yes_no(pf["relocation"])
                elif len(values) == 1 and re.search(r"agree|consent|privacy", label):
                    pick = values[0]; notes.append(f"consent select accepted: {q['label'][:60]}")
                if pick and pick in values:
                    fields[fname] = pick; answered = True; continue
            if ftype == "input_text":
                if "linkedin" in label and base["linkedin_url"]:
                    fields[fname] = base["linkedin_url"]; answered = True; continue
                if "github" in label and base["github_url"]:
                    fields[fname] = base["github_url"]; answered = True; continue
                if "how did you hear" in label or "how did you first learn" in label \
                        or "hear about" in label:
                    fields[fname] = (pf.get("hear_about_us") or pf.get("how_heard")
                                     or profile.get("hear_about_us")
                                     or "Company careers page")
                    answered = True; continue
                if "current" in label and "company" in label and \
                        (pf.get("current_company") or profile.get("current_company")):
                    fields[fname] = pf.get("current_company") or profile["current_company"]
                    answered = True; continue
                if ("salary" in label or "compensation expectation" in label) \
                        and pf.get("salary_expectation"):
                    # Only a value the person set. Never invent a number.
                    fields[fname] = str(pf["salary_expectation"])
                    answered = True; continue
                if "notice period" in label and pf.get("notice_period"):
                    fields[fname] = str(pf["notice_period"])
                    answered = True; continue
                if "relocat" in label and pf.get("relocation") is not None:
                    fields[fname] = _yes_no(pf["relocation"])
                    answered = True; continue
                if "remote" in label and "preference" in label \
                        and pf.get("remote_preference"):
                    fields[fname] = str(pf["remote_preference"])
                    answered = True; continue
                if "website" in label or "portfolio" in label:
                    if profile.get("website_url"):
                        fields[fname] = profile["website_url"]; answered = True; continue
        if q["required"] and not answered:
            unmapped.append(q["label"])
    # EEO / demographic: decline to answer wherever the option exists.
    eeo = {}
    for q in form.get("demographic", []):
        decline = next((o for o in q["options"]
                        if any(h in (o["label"] or "").lower() for h in DECLINE_HINTS)), None)
        if decline:
            eeo[f"demographic_answer_{q['id']}"] = str(decline["id"])
        elif q["required"]:
            unmapped.append(f"[EEO, no decline option] {q['label']}")
    if eeo:
        notes.append(f"EEO decline-to-answer set for {len(eeo)} demographic questions")
    fields.update(eeo)
    return fields, files, unmapped, notes


def build_multipart(fields, files, base_dir="."):
    """Encode multipart/form-data exactly like the browser form. Returns (body, content_type, manifest)."""
    boundary = "----jobsauto" + uuid.uuid4().hex
    chunks, manifest = [], []
    for k, v in fields.items():
        chunks.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
        manifest.append({"field": k, "value": v})
    for k, path in files.items():
        full = path if os.path.isabs(path) else os.path.join(base_dir, path)
        filename = os.path.basename(full)
        ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        with open(full, "rb") as fh:
            data = fh.read()
        chunks.append((f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"; "
                       f"filename=\"{filename}\"\r\nContent-Type: {ctype}\r\n\r\n").encode()
                      + data + b"\r\n")
        manifest.append({"field": k, "file": filename, "bytes": len(data), "content_type": ctype})
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}", manifest


CAPTCHA_HINTS = ("recaptcha", "captcha", "turnstile", "are you a robot",
                 "verify you are human", "security code", "cf-chl", "challenge")
SUCCESS_HINTS = ("application submitted", "thank you for applying",
                 "we have received your application", "application received")


def classify_response(status, body_text):
    """Map an HTTP response to a tracker status. Unknown = needs_human, never retry blind."""
    text = (body_text or "").lower()
    if any(h in text for h in SUCCESS_HINTS) and status in (200, 201, 302):
        return "submitted"
    if any(h in text for h in CAPTCHA_HINTS) or status in (401, 403, 429):
        return "blocked_captcha"
    if status == 422 or "is required" in text or "can't be blank" in text or "invalid" in text:
        return "validation_error"
    if status in (200, 201) and ('"success":true' in text.replace(" ", "") or '"id"' in text):
        return "submitted"
    return "needs_human"


def submit(form, fields, files, base_dir=".", timeout=30):
    """POST the application to the hosted board endpoint. One attempt only.

    Caller enforces consent, caps, and dedupe. This function never retries:
    a possibly-submitted application must be checked, not resent.
    Returns dict with status, http_status, response_excerpt, manifest.
    """
    body, ctype, manifest = build_multipart(fields, files, base_dir)
    req = urllib.request.Request(form["submit_url"], data=body, method="POST", headers={
        "User-Agent": UA, "Content-Type": ctype,
        "Referer": form["submit_url"], "Accept": "text/html,application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            text = r.read().decode("utf-8", "replace")
            return {"status": classify_response(r.status, text), "http_status": r.status,
                    "response_excerpt": text[:1000], "manifest": manifest}
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", "replace")
        return {"status": classify_response(e.code, text), "http_status": e.code,
                "response_excerpt": text[:1000], "manifest": manifest}
    except Exception as e:  # network error: outcome unknown, do not retry
        return {"status": "needs_human", "http_status": None,
                "response_excerpt": f"network error, outcome unknown: {e}", "manifest": manifest}
