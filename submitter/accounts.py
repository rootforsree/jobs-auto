#!/usr/bin/env python3
"""Accounts + email verification codes for boards that need sign-in.

Greenhouse hosted boards usually need NO account: the form is public.
Workday and similar boards do. This module is the design for those.

Rules:
- Credentials live OUTSIDE the repo. Profile field `credentials_path` points
  to a JSON file on the person's own machine (chmod 600), shape:
  {"workday": {"email": "...", "password_ref": "vault:..."}}
  Prefer a password-manager reference over a plaintext password. This code
  never writes a password anywhere and never logs one.
- Verification codes are read from the person's own mailbox, with consent:
  Gmail connector when connected, else Muse Mail. The finder below defines
  the exact search; the connector call itself is the stub boundary because
  connector access belongs to the agent running the pipeline, not this CLI.
- Consent gate: account creation and code entry happen only when the profile
  has auto_submit true and a recorded consent date.
"""
import json, os, re, stat

# Exact Gmail search patterns for a verification code from a board.
# {domain} = sender domain, e.g. myworkday.com, greenhouse.io, lever.co.
GMAIL_CODE_QUERIES = [
    "from:{domain} (subject:code OR subject:verify OR subject:verification OR subject:confirm) newer_than:10m",
    "from:{domain} (\"verification code\" OR \"security code\" OR \"one-time\") newer_than:10m",
]
CODE_RE = re.compile(r"\b(\d{6})\b|\b(\d{4})\b")


def extract_code(email_text):
    """Pull a 6-digit (preferred) or 4-digit verification code from email text.

    Prefers a code near the words code/verify/OTP; falls back to the first
    standalone 6-digit number. Returns None when nothing plausible exists.
    """
    if not email_text:
        return None
    for m in re.finditer(r"(?:code|otp|verify|verification|pin)[^\d]{0,40}(\d{6}|\d{4})\b",
                         email_text, re.I):
        return m.group(1)
    m = re.search(r"\b(\d{6})\b", email_text)
    if m:
        return m.group(1)
    m = re.search(r"\b(\d{4})\b", email_text)
    return m.group(1) if m else None


def find_code_via_gmail(domain, gmail_search=None):
    """Stub boundary: the running agent supplies gmail_search(query)->[texts].

    With the Gmail connector connected, the agent runs GMAIL_CODE_QUERIES
    formatted with the domain, reads matching messages from the last
    10 minutes, and passes bodies here. Without a connector, returns
    needs_human so the person pastes the code. Muse Mail works the same
    way when the board mails the Muse address instead.
    """
    if gmail_search is None:
        return {"status": "needs_human",
                "reason": "no mailbox connected; connect Gmail or paste the code",
                "queries": [q.format(domain=domain) for q in GMAIL_CODE_QUERIES]}
    for q in GMAIL_CODE_QUERIES:
        for text in gmail_search(q.format(domain=domain)) or []:
            code = extract_code(text)
            if code:
                return {"status": "code_found", "code": code, "query": q.format(domain=domain)}
    return {"status": "needs_human", "reason": "no code email found in last 10 minutes",
            "queries": [q.format(domain=domain) for q in GMAIL_CODE_QUERIES]}


def load_credentials(profile):
    """Load per-site credential records from profile['credentials_path'].

    Returns {} when unset. Warns (in the return) if the file is group/world
    readable. Values are references or the person's own secrets on their own
    machine; callers must never log or commit them.
    """
    path = profile.get("credentials_path")
    if not path or not os.path.exists(path):
        return {"sites": {}, "warning": "no credentials_path or file missing"}
    mode = stat.S_IMODE(os.stat(path).st_mode)
    warning = None
    if mode & 0o077:
        warning = f"credentials file is mode {oct(mode)}; chmod 600 recommended"
    with open(path) as fh:
        data = json.load(fh)
    return {"sites": data, "warning": warning}


def consent_ok(profile):
    return bool(profile.get("auto_submit")) and bool(profile.get("consent_recorded_date"))
