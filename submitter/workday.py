#!/usr/bin/env python3
"""Workday account factory for jobs-auto.

Workday has no shared candidate account. Every employer tenant
({tenant}.{wdN}.myworkdayjobs.com/{site}) demands its own Candidate Home
account. This module is the factory that makes that a non-event:

1. Tenant discovery: company name or any Workday URL -> tenant, wd host,
   site path. Known tenants live in TENANT_REGISTRY; URLs parse directly.
2. Listings: the public CXS JSON endpoint, no login, no key.
   POST https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs
   20 postings per page, one query caps at 2,000. Detail is a GET on the
   same base plus the posting externalPath.
3. Account vault: one record per person per tenant, stored OUTSIDE the
   repo (default ~/.jobs-auto/vault/<person>/workday_accounts.json, mode
   600). Generated 24+ char unique password per tenant, plus-address
   email alias per tenant so every verification mail lands in one mailbox,
   account state machine, session cookie path plus expiry.
4. Creation and apply plans: exact step lists a Muse browser agent
   executes. Account creation itself is a browser act (captcha token must
   mint in the submitting session); this module prepares everything,
   tracks state, and never creates a real account on its own. First live
   creation happens for a consenting person with their own mailbox.
5. OTP: verification code and link extraction from the person's Gmail,
   reusing accounts.extract_code and its exact search patterns, extended
   with Workday sender domains.

Consent gate, same as everywhere in jobs-auto: no recorded consent
(auto_submit true plus consent_recorded_date) means no account, no plan
for a real person. Dry runs and tests use fake people only.

CLI:
  python3 workday.py tenants
  python3 workday.py listings <company-or-url> [--search TEXT] [--pages N]
  python3 workday.py detail <company-or-url> <externalPath>
  python3 workday.py account-plan <company-or-url> --profile profiles/x.json
  python3 workday.py vault-status --person NAME [--vault-dir DIR]
"""
import argparse
import json
import os
import re
import secrets
import stat
import string
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from accounts import GMAIL_CODE_QUERIES, consent_ok, extract_code  # noqa: E402

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
PAGE_SIZE = 20
QUERY_CAP = 2000

# ---------------------------------------------------------------- tenants

@dataclass(frozen=True)
class Tenant:
    company: str
    tenant: str
    wd: str          # wd1, wd3, wd5, wd12, ...
    site: str        # site path segment, e.g. NVIDIAExternalCareerSite
    verified: str = ""   # ISO date listings were verified live, "" = unverified

    @property
    def host(self):
        return f"{self.tenant}.{self.wd}.myworkdayjobs.com"

    @property
    def site_url(self):
        return f"https://{self.host}/{self.site}"

    @property
    def cxs_base(self):
        return f"https://{self.host}/wday/cxs/{self.tenant}/{self.site}"

    def job_url(self, external_path):
        return f"https://{self.host}/{self.site}{external_path}"

    def apply_url(self, external_path):
        return f"{self.job_url(external_path)}/apply"


# Verified live 2026-12-23 from this machine (CXS listings returned):
# nvidia total capped 2000, adobe 282, intel 821, target capped 2000,
# paypal 492. Others are known tenant patterns, unverified until probed.
TENANT_REGISTRY = {
    "nvidia": Tenant("NVIDIA", "nvidia", "wd5", "NVIDIAExternalCareerSite", "2026-12-23"),
    "adobe": Tenant("Adobe", "adobe", "wd5", "external_experienced", "2026-12-23"),
    "intel": Tenant("Intel", "intel", "wd1", "External", "2026-12-23"),
    "target": Tenant("Target", "target", "wd5", "targetcareers", "2026-12-23"),
    "paypal": Tenant("PayPal", "paypal", "wd1", "jobs", "2026-12-23"),
    "salesforce": Tenant("Salesforce", "salesforce", "wd12", "External_Career_Site"),
    "cisco": Tenant("Cisco", "cisco", "wd5", "Cisco_Careers"),
    "ebay": Tenant("eBay", "ebay", "wd5", "apply"),
    "workday": Tenant("Workday", "workday", "wd5", "Workday"),
    "walmart": Tenant("Walmart", "walmart", "wd5", "WalmartExternal"),
}

WORKDAY_URL_RE = re.compile(
    r"https?://(?P<tenant>[a-z0-9-]+)\.(?P<wd>wd\d+)\.myworkdayjobs\.com"
    r"(?:/(?P<locale>[a-z]{2}-[A-Z]{2}))?/(?P<site>[A-Za-z0-9_-]+)"
    r"(?P<rest>/.*)?$")


def parse_workday_url(url):
    """Any Workday job/site URL -> Tenant, or None if not Workday."""
    m = WORKDAY_URL_RE.match(url.strip())
    if not m:
        return None
    tenant = m.group("tenant")
    known = TENANT_REGISTRY.get(tenant)
    company = known.company if known else tenant.replace("-", " ").title()
    return Tenant(company, tenant, m.group("wd"), m.group("site"))


def resolve_tenant(name_or_url):
    """Company name (registry) or Workday URL -> Tenant. Raises ValueError."""
    if "myworkdayjobs.com" in name_or_url:
        t = parse_workday_url(name_or_url)
        if t:
            return t
        raise ValueError(f"could not parse Workday URL: {name_or_url}")
    key = re.sub(r"[^a-z0-9]", "", name_or_url.lower())
    for slug, t in TENANT_REGISTRY.items():
        if re.sub(r"[^a-z0-9]", "", slug) == key or \
           re.sub(r"[^a-z0-9]", "", t.company.lower()) == key:
            return t
    raise ValueError(
        f"unknown Workday tenant '{name_or_url}'. Paste any job URL from "
        f"their careers site and it parses directly, or add the tenant to "
        f"TENANT_REGISTRY in workday.py after verifying listings live.")


# ------------------------------------------------------------------- HTTP

def _opener():
    """Proxy-aware opener. urllib's default env handling chokes on extra
    proxy keys (all_proxy, node_use_env) present on some machines and
    silently goes direct, which times out behind an egress proxy. Build
    the handler from http/https only."""
    proxies = {}
    for scheme in ("http", "https"):
        val = os.environ.get(f"{scheme}_proxy") or os.environ.get(f"{scheme.upper()}_PROXY")
        if val:
            proxies[scheme] = val
    if proxies:
        return urllib.request.build_opener(urllib.request.ProxyHandler(proxies))
    return urllib.request.build_opener()


def _request(url, tenant, data=None):
    headers = {"User-Agent": UA, "Accept": "application/json",
               "Origin": f"https://{tenant.host}",
               "Referer": tenant.site_url}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    with _opener().open(req, timeout=25) as resp:
        return json.load(resp)


def fetch_listings(tenant, search="", pages=1):
    """CXS listings, paginated 20/page, hard cap 2,000 per query.

    Returns {total, capped, jobs:[{title, external_path, locations,
    posted_on, req_id, url}]}. total is only present on page one; when it
    reads 2000 the tenant has at least that many and search text or facets
    must narrow the query."""
    jobs, total, seen = [], None, set()
    for page in range(max(1, pages)):
        offset = page * PAGE_SIZE
        if offset >= QUERY_CAP:
            break
        body = json.dumps({"appliedFacets": {}, "limit": PAGE_SIZE,
                           "offset": offset, "searchText": search}).encode()
        data = _request(f"{tenant.cxs_base}/jobs", tenant, data=body)
        if page == 0:
            total = data.get("total")
        postings = data.get("jobPostings", [])
        if not postings:
            break
        for p in postings:
            ext = p.get("externalPath", "")
            req_id = (p.get("bulletFields") or [""])[-1]
            key = ext or req_id
            if key in seen:
                continue
            seen.add(key)
            jobs.append({"title": p.get("title", ""), "external_path": ext,
                         "locations": p.get("locationsText", ""),
                         "posted_on": p.get("postedOn", ""),
                         "req_id": req_id, "url": tenant.job_url(ext)})
        if total is not None and len(jobs) >= min(total, QUERY_CAP):
            break
    return {"company": tenant.company, "tenant": tenant.tenant,
            "site": tenant.site, "total": total,
            "capped": total == QUERY_CAP, "fetched": len(jobs), "jobs": jobs}


def fetch_detail(tenant, external_path):
    """Full posting: title, req id, location, description HTML, apply URL."""
    data = _request(f"{tenant.cxs_base}{external_path}", tenant)
    info = data.get("jobPostingInfo", {})
    return {"title": info.get("title"), "req_id": info.get("jobReqId"),
            "location": info.get("location"),
            "posted_on": info.get("postedOn"),
            "description_html": info.get("jobDescription", ""),
            "url": tenant.job_url(external_path),
            "apply_url": tenant.apply_url(external_path)}


# ------------------------------------------------------------------ vault

STATES = ("not_created", "creating", "email_verify_pending", "active",
          "locked", "needs_human")
TRANSITIONS = {
    "not_created": {"creating", "needs_human"},
    "creating": {"email_verify_pending", "active", "locked", "needs_human",
                 "not_created"},
    "email_verify_pending": {"active", "locked", "needs_human", "creating"},
    "active": {"locked", "needs_human", "creating"},   # creating = re-login
    "locked": {"needs_human", "creating"},             # after human unlock
    "needs_human": {"creating", "active", "not_created"},
}


class InvalidTransition(Exception):
    pass


def generate_password(length=28):
    """24+ chars, CSPRNG, all four classes, no ambiguous glyphs."""
    alphabet = (string.ascii_letters + string.digits + "!@#$%^&*()-_=+")
    alphabet = "".join(c for c in alphabet if c not in "lI1O0")
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(max(24, length)))
        if (any(c.islower() for c in pw) and any(c.isupper() for c in pw)
                and any(c.isdigit() for c in pw)
                and any(not c.isalnum() for c in pw)):
            return pw


def email_alias(base_email, tenant_slug):
    """person+wd-{tenant}@domain. One mailbox, filterable per tenant.
    Falls back to base address when plus addressing is impossible."""
    local, _, domain = base_email.partition("@")
    if not domain:
        return base_email
    local = local.split("+")[0]
    return f"{local}+wd-{tenant_slug}@{domain}"


def default_vault_dir(person):
    slug = re.sub(r"[^a-z0-9]+", "-", person.lower()).strip("-")
    return Path.home() / ".jobs-auto" / "vault" / slug


class Vault:
    """Per-person Workday account records. Outside the repo, mode 600.

    File shape: {"person": ..., "accounts": {tenant_slug: record}}.
    Record: company, tenant, wd, site, login_email, password, state,
    created_at, updated_at, session_cookie_file, session_expires_at,
    security_answers (only if tenant asked, from answer bank), history
    (state changes with timestamps and reasons, never secrets).
    """

    def __init__(self, person, vault_dir=None):
        self.person = person
        self.dir = Path(vault_dir) if vault_dir else default_vault_dir(person)
        self.path = self.dir / "workday_accounts.json"
        self.data = {"person": person, "accounts": {}}
        if self.path.exists():
            mode = stat.S_IMODE(self.path.stat().st_mode)
            if mode & 0o077:
                raise PermissionError(
                    f"vault file {self.path} is mode {oct(mode)}; chmod 600 "
                    f"before use. Refusing to read exposed credentials.")
            self.data = json.loads(self.path.read_text())

    def save(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".vault-")
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump(self.data, fh, indent=2)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
            os.chmod(self.path, 0o600)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def get(self, tenant_slug):
        return self.data["accounts"].get(tenant_slug)

    def ensure_account(self, tenant, base_email):
        """Create the vault record (not the Workday account) if missing.
        Generates the per-tenant password and alias exactly once; repeat
        calls return the same record so retries never rotate credentials
        under a half-created account."""
        rec = self.get(tenant.tenant)
        if rec:
            return rec, False
        now = datetime.now(timezone.utc).isoformat()
        rec = {"company": tenant.company, "tenant": tenant.tenant,
               "wd": tenant.wd, "site": tenant.site,
               "login_email": email_alias(base_email, tenant.tenant),
               "base_email": base_email,
               "password": generate_password(),
               "state": "not_created", "created_at": None,
               "updated_at": now, "session_cookie_file": None,
               "session_expires_at": None, "security_answers": {},
               "history": [{"at": now, "state": "not_created",
                            "reason": "vault record created"}]}
        self.data["accounts"][tenant.tenant] = rec
        self.save()
        return rec, True

    def transition(self, tenant_slug, new_state, reason=""):
        rec = self.get(tenant_slug)
        if rec is None:
            raise KeyError(f"no vault record for tenant {tenant_slug}")
        if new_state not in TRANSITIONS[rec["state"]]:
            raise InvalidTransition(
                f"{tenant_slug}: {rec['state']} -> {new_state} not allowed; "
                f"allowed: {sorted(TRANSITIONS[rec['state']])}")
        now = datetime.now(timezone.utc).isoformat()
        rec["state"] = new_state
        rec["updated_at"] = now
        if new_state == "active" and not rec.get("created_at"):
            rec["created_at"] = now
        rec["history"].append({"at": now, "state": new_state,
                               "reason": reason})
        self.save()
        return rec

    def store_session(self, tenant_slug, cookie_blob, ttl_hours=12):
        """Session cookies per tenant, own file, mode 600, expiry tracked.
        cookie_blob is opaque (browser-exported); never logged."""
        rec = self.get(tenant_slug)
        if rec is None:
            raise KeyError(f"no vault record for tenant {tenant_slug}")
        path = self.dir / f"session-{tenant_slug}.json"
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".sess-")
        with os.fdopen(fd, "w") as fh:
            fh.write(cookie_blob if isinstance(cookie_blob, str)
                     else json.dumps(cookie_blob))
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        os.chmod(path, 0o600)
        rec["session_cookie_file"] = str(path)
        rec["session_expires_at"] = (
            datetime.now(timezone.utc) + timedelta(hours=ttl_hours)).isoformat()
        rec["updated_at"] = datetime.now(timezone.utc).isoformat()
        self.save()
        return rec

    def session_valid(self, tenant_slug):
        rec = self.get(tenant_slug)
        if not rec or not rec.get("session_cookie_file"):
            return False
        if not os.path.exists(rec["session_cookie_file"]):
            return False
        exp = rec.get("session_expires_at")
        if not exp:
            return False
        return datetime.fromisoformat(exp) > datetime.now(timezone.utc)

    def public_status(self):
        """Redacted view for reports: no passwords, no cookies."""
        out = []
        for slug, rec in sorted(self.data["accounts"].items()):
            out.append({"tenant": slug, "company": rec["company"],
                        "login_email": rec["login_email"],
                        "state": rec["state"],
                        "created_at": rec.get("created_at"),
                        "session_valid": self.session_valid(slug)})
        return out


# -------------------------------------------------------------------- OTP

WORKDAY_SENDER_DOMAINS = ("myworkday.com", "myworkdayjobs.com")
VERIFY_LINK_RE = re.compile(
    r"https?://[^\s\"'<>]*(?:myworkday\.com|myworkdayjobs\.com)[^\s\"'<>]*"
    r"(?:verif|confirm|activate|token)[^\s\"'<>]*", re.I)


def gmail_queries(tenant):
    """Exact Gmail searches for this tenant's verification mail. Tenant
    slug in the query keeps one company's code from matching another's."""
    queries = []
    for domain in WORKDAY_SENDER_DOMAINS:
        for q in GMAIL_CODE_QUERIES:
            queries.append(q.format(domain=domain))
    queries.append(
        f"from:(myworkday.com OR myworkdayjobs.com) {tenant.tenant} "
        f"(subject:verify OR subject:verification OR subject:confirm "
        f"OR subject:activate) newer_than:10m")
    return queries


def extract_verify_link(email_text):
    if not email_text:
        return None
    m = VERIFY_LINK_RE.search(email_text)
    return m.group(0).rstrip(").,") if m else None


def parse_verification_email(email_text):
    """Code, link, or neither. Link wins when both exist: clicking in the
    same browser session verifies and keeps the wizard alive."""
    link = extract_verify_link(email_text)
    code = extract_code(email_text)
    if link:
        return {"kind": "link", "link": link, "code": code}
    if code:
        return {"kind": "code", "code": code, "link": None}
    return {"kind": "none", "code": None, "link": None}


# ------------------------------------------------------------- plan specs

FAILURE_TAXONOMY = {
    "email_already_registered":
        "Signup says the email exists. Do not create a second account. "
        "Switch to Sign In, use Forgot Password, pull the reset link/code "
        "from Gmail with gmail_queries(), set the vault password as the "
        "new password, transition creating -> active with reason "
        "'recovered existing account'.",
    "sms_mfa":
        "Tenant demands a text-message code. Hard stop: transition to "
        "needs_human, reason 'tenant requires SMS MFA'. No burner numbers, "
        "no VOIP, no relayed codes. Person finishes that tenant by hand.",
    "account_locked":
        "Lockout banner or repeated sign-in failure. Transition to locked, "
        "stop all attempts on this tenant today. Human unlocks via the "
        "tenant recovery flow, then locked -> creating for re-login.",
    "sso_only":
        "Tenant offers only employee SSO / social sign-in with no email "
        "account creation. Skip the tenant: needs_human, reason 'SSO-only "
        "tenant, no candidate account path'. Never use the person's "
        "personal social login.",
    "captcha_loop":
        "Captcha challenges repeatedly or hard-blocks. Solve in session "
        "once per BROWSER_SUBMIT.md step 12; one retry total. Still "
        "blocked: needs_human with the page text, tenant marked manual. "
        "No solver services, no retry loop, repeated failed signups lock "
        "emails.",
    "no_verification_mail":
        "No code or link after 10 minutes of polling every 20 seconds. "
        "State stays email_verify_pending, report needs_human with the "
        "exact queries run. One resend click maximum, then stop.",
    "plus_alias_rejected":
        "Form rejects the plus-address alias. Retry once with the base "
        "email, update login_email in the vault record, note the fallback "
        "in history. Verification mail still lands in the same mailbox.",
}


def creation_plan(tenant, profile, vault):
    """Exact browser steps to create this tenant account. Returns a brief
    dict; executing it is the browser agent's job. Consent-gated."""
    if not consent_ok(profile):
        return {"status": "needs_human",
                "reason": "consent gate: profile needs auto_submit true and "
                          "consent_recorded_date before any account creation"}
    rec, fresh = vault.ensure_account(tenant, profile["email"])
    if rec["state"] == "active":
        return {"status": "already_active", "tenant": tenant.tenant,
                "login_email": rec["login_email"],
                "session_valid": vault.session_valid(tenant.tenant),
                "next": "reuse session or re-login; do not create again"}
    return {
        "status": "plan_ready", "company": tenant.company,
        "tenant": tenant.tenant, "site_url": tenant.site_url,
        "login_email": rec["login_email"], "state": rec["state"],
        "password_source": f"vault record {tenant.tenant} in {vault.path} "
                           f"(read at fill time only, never log)",
        "gmail_queries": gmail_queries(tenant),
        "steps": [
            f"1. Vault: transition {tenant.tenant} -> creating. One tenant "
            f"account creation at a time per person.",
            f"2. Open {tenant.site_url} in the browser. Click Sign In, "
            f"then Create Account. If only SSO/social options exist, stop: "
            f"failure sso_only.",
            f"3. Fill email {rec['login_email']} and the vault password "
            f"(24+ chars, unique to this tenant). Confirm-password field "
            f"gets the same value. If the plus alias is rejected, failure "
            f"plus_alias_rejected.",
            "4. Security questions if asked: answer bank only, store "
            "answers in the vault record security_answers. No recorded "
            "answer means needs_human. Never invent one.",
            "5. Captcha if presented: solve in this session, human pace "
            "(BROWSER_SUBMIT.md step 12). Loop or hard block: failure "
            "captcha_loop, one retry total.",
            "6. Submit Create Account once. Email-exists error: failure "
            "email_already_registered (login plus password reset path).",
            "7. Vault: transition -> email_verify_pending. Poll Gmail "
            "every 20 seconds up to 10 minutes with gmail_queries above. "
            "Match sender domain to this tenant before trusting a message.",
            "8. Verification link: open it in the SAME browser session, "
            "then return to the wizard tab. Code instead: type it once, "
            "discard it, never log it. SMS demand at any point: failure "
            "sms_mfa. Nothing after 10 minutes: failure "
            "no_verification_mail, one resend click maximum.",
            "9. Complete Candidate Home profile basics from the answer "
            "bank: name, phone, location, links. Leave unknown fields "
            "blank rather than inventing.",
            "10. Vault: transition -> active, store session cookies via "
            "store_session(), record created_at. Report login_email and "
            "state only, never the password or code.",
        ],
        "failures": FAILURE_TAXONOMY,
    }


WIZARD_STEPS = [
    ("autofill_resume",
     "Choose Autofill with Resume, upload the tailored PDF, wait for the "
     "parse. Parser output is a draft, never the truth."),
    ("my_information",
     "Verify name, email (vault login_email), phone, address, links "
     "against the packet field by field. Fix every parser error."),
    ("my_experience",
     "Verify every work entry (company, title, dates, current-job flag) "
     "and education entry. Delete wrong or duplicated parser entries. "
     "Languages and skills do not autofill; add from profile/answer bank "
     "only."),
    ("application_questions",
     "Screening questions from the answer bank only. Sponsorship, "
     "location, salary, licenses: recorded truthful answer or "
     "needs_human listing each unknown verbatim."),
    ("voluntary_disclosures",
     "EEO and Self Identify: decline options, unless the profile records "
     "an explicit choice the person made."),
    ("review",
     "Read the full summary against the packet. Screenshot the review "
     "page to submitter/logs/. Fix by going back a step, never by "
     "submitting and hoping."),
    ("submit",
     "Submit once. Capture confirmation text and number, screenshot the "
     "confirmation page, update tracker per BROWSER_SUBMIT.md step 14. "
     "Unclear outcome: needs_human, never a second submit."),
]


def verify_parsed_fields(profile, parsed):
    """Field-by-field check of Workday resume-parse output vs profile.
    Returns mismatches [{field, expected, parsed}]; empty means clean.
    The browser agent fixes every mismatch by typing the profile value."""
    checks = {
        "first_name": (profile.get("name", "").split() or [""])[0],
        "last_name": (profile.get("name", "").split() or ["", ""])[-1],
        "email": profile.get("email", ""),
        "phone": profile.get("phone", ""),
        "location": profile.get("location", ""),
        "current_company": profile.get("current_company", ""),
        "linkedin_url": profile.get("linkedin_url", ""),
    }
    mismatches = []
    for field, expected in checks.items():
        if not expected:
            continue
        got = str(parsed.get(field, "")).strip()
        norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())  # noqa: E731
        if norm(got) != norm(str(expected)):
            mismatches.append({"field": field, "expected": expected,
                               "parsed": got})
    return mismatches


def apply_plan(tenant, profile, vault, external_path):
    """Wizard brief for one job once the account is active."""
    rec = vault.get(tenant.tenant)
    if not rec or rec["state"] != "active":
        return {"status": "account_not_active",
                "state": rec["state"] if rec else "not_created",
                "next": "run creation_plan first"}
    return {"status": "plan_ready", "company": tenant.company,
            "tenant": tenant.tenant,
            "apply_url": tenant.apply_url(external_path),
            "login_email": rec["login_email"],
            "session_valid": vault.session_valid(tenant.tenant),
            "steps": [f"{i+1}. {name}: {desc}"
                      for i, (name, desc) in enumerate(WIZARD_STEPS)],
            "parse_check": "verify_parsed_fields(profile, parsed) must "
                           "return [] before leaving My Experience"}


# -------------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tenants")
    p = sub.add_parser("listings"); p.add_argument("company")
    p.add_argument("--search", default=""); p.add_argument("--pages", type=int, default=1)
    p = sub.add_parser("detail"); p.add_argument("company"); p.add_argument("external_path")
    p = sub.add_parser("account-plan"); p.add_argument("company")
    p.add_argument("--profile", required=True)
    p.add_argument("--vault-dir", default=None)
    p = sub.add_parser("vault-status"); p.add_argument("--person", required=True)
    p.add_argument("--vault-dir", default=None)
    args = ap.parse_args(argv)

    if args.cmd == "tenants":
        print(json.dumps([asdict(t) | {"site_url": t.site_url}
                          for t in TENANT_REGISTRY.values()], indent=2))
    elif args.cmd == "listings":
        t = resolve_tenant(args.company)
        out = fetch_listings(t, search=args.search, pages=args.pages)
        print(json.dumps(out, indent=2))
    elif args.cmd == "detail":
        t = resolve_tenant(args.company)
        out = fetch_detail(t, args.external_path)
        out["description_html"] = out["description_html"][:500] + "..."
        print(json.dumps(out, indent=2))
    elif args.cmd == "account-plan":
        profile = json.loads(Path(args.profile).read_text())
        t = resolve_tenant(args.company)
        vault = Vault(profile["name"], args.vault_dir)
        print(json.dumps(creation_plan(t, profile, vault), indent=2))
    elif args.cmd == "vault-status":
        vault = Vault(args.person, args.vault_dir)
        print(json.dumps({"person": args.person, "vault": str(vault.path),
                          "accounts": vault.public_status()}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
