#!/usr/bin/env python3
"""Generic HTML form adapter: any job posting URL in, dry-run packet out.

Detects the ATS from URL and DOM fingerprints, extracts the application
form fields (name, label, type, required, options), detects captcha
kind, and maps a profile onto the fields. This is the any-board layer:
known ATSs get named, unknown company pages still produce a packet the
browser step can finish. It never submits; submit_guarded returns the
browser handoff. JS-rendered forms with no server HTML return
needs_browser with whatever metadata the page carried.
"""
import json, re, urllib.parse, urllib.request
from html.parser import HTMLParser

UA = {"User-Agent": "Mozilla/5.0 (compatible; jobs-auto/0.1)"}

ATS_FINGERPRINTS = [
    ("greenhouse", [r"greenhouse\.io", r"boards\.greenhouse", r"grnhse"]),
    ("lever", [r"lever\.co", r"jobs\.lever"]),
    ("ashby", [r"ashbyhq\.com", r"jobs\.ashby"]),
    ("workday", [r"myworkdayjobs\.com", r"workday\.com", r"wd\d+\.myworkday"]),
    ("smartrecruiters", [r"smartrecruiters\.com"]),
    ("workable", [r"workable\.com", r"apply\.workable"]),
    ("jobvite", [r"jobvite\.com", r"jobs\.jobvite"]),
    ("icims", [r"icims\.com"]),
    ("taleo", [r"taleo\.net", r"oraclecloud\.com.*recruit"]),
    ("bamboohr", [r"bamboohr\.com"]),
    ("recruitee", [r"recruitee\.com", r"careers\..*/o/"]),
    ("personio", [r"personio\.(com|de)"]),
    ("teamtailor", [r"teamtailor\.com"]),
    ("linkedin", [r"linkedin\.com/jobs"]),
    ("indeed", [r"indeed\.(com|co\.uk|ca|de|in|com\.au)"]),
]

CAPTCHA_FINGERPRINTS = [
    ("recaptcha", [r"recaptcha", r"g-recaptcha"]),
    ("hcaptcha", [r"hcaptcha", r"h-captcha"]),
    ("turnstile", [r"turnstile", r"challenges\.cloudflare"]),
    ("datadome", [r"datadome"]),
]


def detect_ats(url, html=""):
    hay = (url or "") + " " + (html or "")
    for name, patterns in ATS_FINGERPRINTS:
        if any(re.search(p, hay, re.I) for p in patterns):
            # URL match beats a stray mention in page text for known ATSs
            if any(re.search(p, url or "", re.I) for p in patterns):
                return name
    for name, patterns in ATS_FINGERPRINTS:
        if any(re.search(p, hay, re.I) for p in patterns):
            return name
    return "custom"


def detect_captcha(html):
    for name, patterns in CAPTCHA_FINGERPRINTS:
        if any(re.search(p, html or "", re.I) for p in patterns):
            return name
    return None


class _FormParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.fields, self.forms = [], []
        self._label_for, self._label_text, self._in_label = {}, "", None
        self._select, self._option = None, None
        self.title, self._in_title = "", False
        self.meta = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self._in_title = True
        elif tag == "meta" and a.get("property", "").startswith("og:"):
            self.meta[a["property"][3:]] = a.get("content", "")
        elif tag == "form":
            self.forms.append({"action": a.get("action", ""),
                               "method": (a.get("method") or "get").lower()})
        elif tag == "label":
            self._in_label = a.get("for", "")
            self._label_text = ""
        elif tag in ("input", "textarea") and a.get("name"):
            if a.get("type") in ("hidden", "submit", "button", "image"):
                return
            self.fields.append({
                "name": a["name"], "label": a.get("placeholder", ""),
                "type": a.get("type", tag),
                "required": "required" in a or a.get("aria-required") == "true",
                "options": []})
        elif tag == "select" and a.get("name"):
            self._select = {"name": a["name"], "label": "",
                            "type": "select",
                            "required": "required" in a, "options": []}
            self.fields.append(self._select)
        elif tag == "option" and self._select is not None:
            self._option = a.get("value", "")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "label" and self._in_label is not None:
            if self._in_label:
                self._label_for[self._in_label] = self._label_text.strip()
            self._in_label = None
        elif tag == "select":
            self._select = None
        elif tag == "option":
            self._option = None

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._in_label is not None:
            self._label_text += data
        if self._select is not None and self._option is not None:
            label = data.strip()
            if label:
                self._select["options"].append(
                    {"value": self._option or label, "label": label})


def fetch_page(url, timeout=30):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        final = r.geturl()
        html = r.read().decode("utf-8", "ignore")
    return final, html


def extract_job_text(html):
    """Best-effort JD text: JSON-LD JobPosting first, then visible text."""
    for m in re.finditer(
            r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>',
            html, re.S | re.I):
        try:
            data = json.loads(m.group(1))
        except Exception:
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                org = (item.get("hiringOrganization") or {}).get("name", "")
                loc = item.get("jobLocation") or {}
                if isinstance(loc, list):
                    loc = loc[0] if loc else {}
                addr = (loc.get("address") or {}) if isinstance(loc, dict) else {}
                return {"title": item.get("title", ""), "company": org,
                        "location": ", ".join(filter(None, [
                            addr.get("addressLocality", ""),
                            addr.get("addressCountry", "")])),
                        "description_plain": re.sub(
                            r"<[^>]+>", " ",
                            item.get("description", "")).strip()}
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return {"title": "", "company": "", "location": "",
            "description_plain": re.sub(r"\s+", " ", text).strip()[:20000]}


def fetch_form(url):
    final, html = fetch_page(url)
    parser = _FormParser()
    parser.feed(html)
    for f in parser.fields:
        if not f["label"]:
            f["label"] = parser._label_for.get(f["name"], "")
    job = extract_job_text(html)
    if not job["title"]:
        job["title"] = parser.meta.get("title") or parser.title.strip()
    return {
        "ats": detect_ats(final, html),
        "url": url, "final_url": final,
        "fields": parser.fields,
        "forms": parser.forms,
        "captcha": detect_captcha(html),
        "job": job,
        "needs_browser": len(parser.fields) == 0,
        "html_bytes": len(html),
    }


def fetch_listings(board):
    raise NotImplementedError(
        "generic adapter takes posting URLs, not boards; use intake.py")


_FIELD_HINTS = [
    (r"first.?name", lambda p: (p.get("name") or "").split(" ")[0]),
    (r"last.?name|surname", lambda p: " ".join((p.get("name") or "").split(" ")[1:])),
    (r"full.?name|^name$", lambda p: p.get("name", "")),
    (r"e-?mail", lambda p: p.get("email", "")),
    (r"phone|mobile|telephone", lambda p: p.get("phone", "")),
    (r"linkedin", lambda p: p.get("linkedin_url", "")),
    (r"github", lambda p: p.get("github_url", "")),
    (r"current.?company|employer", lambda p: p.get("current_company", "")),
    (r"location|city", lambda p: p.get("location", "")),
    (r"resume|cv|upload", lambda p: p.get("resume_path", "")),
    (r"sponsor", lambda p: "Yes" if p.get("sponsorship_needed") else "No"),
    (r"authoriz|eligible|right to work|work permit",
     lambda p: p.get("work_auth", "")),
    (r"hear about|source", lambda p: p.get("hear_about_us", "")),
    (r"salary|compensation", lambda p: p.get("salary_expectation", "")),
    (r"notice", lambda p: p.get("notice_period", "")),
]


def map_fields(form, profile, packet=None):
    mapped, unmapped = {}, []
    for f in form.get("fields", []):
        hay = (f["name"] + " " + f.get("label", "")).lower()
        value = None
        for pattern, getter in _FIELD_HINTS:
            if re.search(pattern, hay):
                value = getter(profile)
                break
        if value:
            mapped[f["name"]] = value
        elif f.get("required"):
            unmapped.append(f)
    return {"mapped": mapped, "unmapped_required": unmapped,
            "complete": not unmapped}


def dry_run_packet(url, profile):
    form = fetch_form(url)
    mapping = map_fields(form, profile)
    return {"source": "generic", "ats": form["ats"], "url": form["final_url"],
            "job": form["job"], "captcha": form["captcha"],
            "fields": form["fields"], "mapping": mapping,
            "status": "needs_browser" if form["needs_browser"]
            else "ready_to_submit",
            "person": profile.get("name")}


def submit_guarded(packet, really=False):
    return {"status": "dry_run" if not really else "needs_human",
            "detail": "generic pages submit via browser step with the "
                      "prefilled packet; captcha solved in session, "
                      "never bypassed headless"}


if __name__ == "__main__":
    import sys
    print(json.dumps(dry_run_packet(sys.argv[1], {}), indent=2)[:4000])
