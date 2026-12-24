#!/usr/bin/env python3
"""outreach.py - recruiter outreach drafts, follow-ups, and reply tracking.

Part of the jobs-auto system for the owner's friends. The daily pipeline
applies to matching jobs with tailored resumes. This module owns what
happens after an application goes out:

  1. Contacts: who at the company might own the role, found only from
     legitimately public sources (see find_contacts and the README).
  2. Drafts: one short email per application, saved as a file plus a
     database row. Nothing is ever sent by this module.
  3. Follow-ups: one follow-up draft after 5 business days of silence,
     a second after 5 more, then stop forever.
  4. Reply tracking: classify replies found in the friend's mailbox
     (interview / assessment / rejection / other) and write alert rows.

Sending boundary, hard rule:
  A real send needs the friend's own mailbox connected (Gmail connector)
  and that friend's explicit consent to send as them. This module only
  records status 'ready_to_send' with the full payload JSON. A separate
  sender step, run with consent, does the actual sending. Tests never
  send anything.

Contact confidence rules:
  - 'high'   : email published by the company itself (careers page,
               Greenhouse job page, press page).
  - 'medium' : named person in a public role listing, email not
               published but the company publishes its email pattern.
  - 'low'    : pattern guess only (first.last@company.com style).
               Low-confidence contacts are NEVER auto-sent and never
               marked ready_to_send. A human checks them first.

No LinkedIn scraping. No data-broker APIs. No purchased email lists.
"""

import argparse
import json
import os
import re
import sqlite3
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(HERE, "outreach.db")
DRAFTS_DIR = os.path.join(HERE, "drafts")

SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY,
    person_profile TEXT NOT NULL,       -- friend id, e.g. 'friend-a'
    company TEXT NOT NULL,
    name TEXT,
    role TEXT,                          -- recruiter / hiring_manager / unknown
    email TEXT,
    source TEXT NOT NULL,               -- where this came from
    confidence TEXT NOT NULL CHECK (confidence IN ('high','medium','low')),
    created_at TEXT NOT NULL,
    UNIQUE(person_profile, company, email)
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    person_profile TEXT NOT NULL,
    company TEXT NOT NULL,
    job_title TEXT,
    job_url TEXT,
    contact_id INTEGER REFERENCES contacts(id),
    direction TEXT NOT NULL CHECK (direction IN ('outbound','inbound')),
    kind TEXT NOT NULL DEFAULT 'initial',  -- initial / followup1 / followup2 / reply
    thread_id TEXT,
    subject TEXT,
    body_path TEXT,                     -- draft file on disk
    payload_json TEXT,                  -- full send payload when ready
    sent_at TEXT,                       -- set only by the real sender step
    status TEXT NOT NULL,               -- draft / ready_to_send / sent / received / blocked_low_confidence
    classification TEXT,                -- inbound only: interview/assessment/rejection/other
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY,
    person_profile TEXT NOT NULL,
    company TEXT NOT NULL,
    kind TEXT NOT NULL,                 -- interview / assessment / rejection / reply / followup_due
    summary TEXT NOT NULL,
    message_id INTEGER REFERENCES messages(id),
    created_at TEXT NOT NULL,
    delivered INTEGER NOT NULL DEFAULT 0
);
"""


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path=DEFAULT_DB):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


# ---------------------------------------------------------------- contacts

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def greenhouse_job_contacts(board, job_id):
    """Read one public Greenhouse job posting and pull published emails.

    Greenhouse public API: GET /v1/boards/{board}/jobs/{id}?questions=true
    Some postings name a recruiter contact or a recruiting inbox in the
    description text. Anything the company published there is high
    confidence. Most postings publish nothing, and that is expected.
    """
    url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}"
    req = urllib.request.Request(url, headers={"User-Agent": "jobs-auto-outreach/0.1"})
    with urllib.request.urlopen(req, timeout=20) as r:
        job = json.load(r)
    text = re.sub(r"<[^>]+>", " ", job.get("content") or "")
    emails = sorted(set(EMAIL_RE.findall(text)))
    return {
        "company": board,
        "title": job.get("title"),
        "url": job.get("absolute_url"),
        "published_emails": emails,
    }


def pattern_guesses(name, domain):
    """Common corporate email patterns. LOW confidence, always.

    These exist so a human can eyeball likely addresses. They are never
    auto-sent. Guessing wrong emails a stranger, and enough bounces get
    a mailbox flagged as spam, which hurts the friend.
    """
    parts = [p.lower() for p in re.split(r"[^A-Za-z]+", name or "") if p]
    if len(parts) < 2 or not domain:
        return []
    first, last = parts[0], parts[-1]
    return [
        f"{first}.{last}@{domain}",
        f"{first[0]}{last}@{domain}",
        f"{first}@{domain}",
        f"{first}_{last}@{domain}",
    ]


def add_contact(conn, person_profile, company, name, role, email, source, confidence):
    cur = conn.execute(
        "INSERT OR IGNORE INTO contacts"
        " (person_profile, company, name, role, email, source, confidence, created_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (person_profile, company, name, role, email, source, confidence, now_iso()),
    )
    conn.commit()
    if cur.lastrowid:
        return cur.lastrowid
    row = conn.execute(
        "SELECT id FROM contacts WHERE person_profile=? AND company=? AND email=?",
        (person_profile, company, email),
    ).fetchone()
    return row["id"] if row else None


# ------------------------------------------------------------------ drafts

INITIAL_TEMPLATE = """Subject: {name} - applied for {job_title} at {company}

Hi {greeting_name},

I just applied for the {job_title} role at {company} and wanted to put a face to the application.

Two things from my background that map directly to this role:
- {proof1}
- {proof2}

My resume is attached. If it looks like a fit, I would love 20 minutes to talk through how I would approach the work. If someone else owns this role, a pointer to them would mean a lot.

Thanks for your time,
{name}
{contact_line}
"""

FOLLOWUP_TEMPLATE = """Subject: Re: {name} - applied for {job_title} at {company}

Hi {greeting_name},

Quick follow-up on my application for the {job_title} role at {company}. Still very interested, and happy to share work samples or references if that helps.

No worries if the timing is off. A one-line reply either way would help me plan.

Thanks,
{name}
{contact_line}
"""


def draft_email(profile, company, job_title, contact, kind="initial"):
    """Build subject and body text for one outreach email. Pure function."""
    greeting = (contact.get("name") or "").split()[0] if contact.get("name") else "there"
    proofs = profile.get("proof_points") or ["relevant experience for this role",
                                              "a track record of shipping"]
    template = INITIAL_TEMPLATE if kind == "initial" else FOLLOWUP_TEMPLATE
    text = template.format(
        name=profile["name"],
        job_title=job_title,
        company=company,
        greeting_name=greeting,
        proof1=proofs[0],
        proof2=proofs[1] if len(proofs) > 1 else proofs[0],
        contact_line=profile.get("contact_line", ""),
    )
    subject = text.splitlines()[0].replace("Subject: ", "", 1)
    body = "\n".join(text.splitlines()[2:])
    return subject, body


def create_draft(conn, profile, company, job_title, job_url, contact, kind="initial",
                 drafts_dir=DRAFTS_DIR):
    """Save a draft file plus db row. Marks ready_to_send only when the
    contact email is high or medium confidence AND the profile records
    mailbox consent. Otherwise it stays 'draft' or is blocked."""
    subject, body = draft_email(profile, company, job_title, contact, kind)
    os.makedirs(drafts_dir, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    fname = f"{profile['id']}-{company}-{kind}-{stamp}.txt"
    path = os.path.join(drafts_dir, fname)
    with open(path, "w") as f:
        f.write(f"To: {contact.get('email') or '(no email)'}\nSubject: {subject}\n\n{body}")

    payload = {
        "to": contact.get("email"),
        "subject": subject,
        "body": body,
        "attachments": [profile["resume_path"]] if profile.get("resume_path") else [],
        "from_profile": profile["id"],
    }
    if contact.get("confidence") == "low":
        status = "blocked_low_confidence"
    elif profile.get("mailbox_connected") and profile.get("send_consent"):
        status = "ready_to_send"
    else:
        status = "draft"

    cur = conn.execute(
        "INSERT INTO messages (person_profile, company, job_title, job_url,"
        " contact_id, direction, kind, thread_id, subject, body_path,"
        " payload_json, sent_at, status, created_at)"
        " VALUES (?,?,?,?,?,'outbound',?,?,?,?,?,NULL,?,?)",
        (profile["id"], company, job_title, job_url, contact.get("id"), kind,
         f"{profile['id']}:{company}:{job_title}", subject, path,
         json.dumps(payload), status, now_iso()),
    )
    conn.commit()
    return {"message_id": cur.lastrowid, "status": status, "path": path,
            "subject": subject}


def send_stub(conn, message_id):
    """The sending boundary. This module never sends.

    A real send requires, per friend:
      1. Their own mailbox connected through the Gmail connector.
      2. Their explicit consent to send as them, recorded on the profile.
    When both exist, the sender step reads payload_json from a
    'ready_to_send' row, sends via Gmail, then sets status='sent' and
    sent_at. Until then this function only reports what is missing.
    """
    row = conn.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
    if row is None:
        return {"ok": False, "reason": "no such message"}
    if row["status"] == "blocked_low_confidence":
        return {"ok": False, "reason": "low-confidence email, human must verify first"}
    if row["status"] != "ready_to_send":
        return {"ok": False,
                "reason": "not ready: needs friend mailbox connected plus send consent"}
    return {"ok": True, "reason": "ready; sender step with Gmail connector does the send",
            "payload": json.loads(row["payload_json"])}


# --------------------------------------------------------------- follow-ups

def business_days_between(start, end):
    """Whole business days from start (exclusive) to end (inclusive)."""
    if isinstance(start, str):
        start = date.fromisoformat(start[:10])
    if isinstance(end, str):
        end = date.fromisoformat(end[:10])
    days, cur = 0, start
    while cur < end:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            days += 1
    return days


def due_followups(conn, today=None):
    """Threads owed a follow-up draft.

    Rule: initial sent, no inbound reply, 5+ business days since last
    outbound = follow-up 1 due. Same again after follow-up 1 = follow-up
    2 due. After follow-up 2, stop forever. Drafts do not count as sent;
    only rows with status='sent' start the clock.
    """
    today = today or date.today()
    threads = conn.execute(
        "SELECT person_profile, company, job_title, thread_id FROM messages"
        " WHERE direction='outbound' AND status='sent' GROUP BY thread_id"
    ).fetchall()
    due = []
    for t in threads:
        replied = conn.execute(
            "SELECT COUNT(*) c FROM messages WHERE thread_id=? AND direction='inbound'",
            (t["thread_id"],),
        ).fetchone()["c"]
        if replied:
            continue
        outs = conn.execute(
            "SELECT kind, sent_at FROM messages WHERE thread_id=?"
            " AND direction='outbound' AND status='sent' ORDER BY sent_at",
            (t["thread_id"],),
        ).fetchall()
        if len(outs) >= 3:  # initial + 2 follow-ups: done
            continue
        last = outs[-1]
        if business_days_between(last["sent_at"], today) >= 5:
            due.append({
                "person_profile": t["person_profile"],
                "company": t["company"],
                "job_title": t["job_title"],
                "thread_id": t["thread_id"],
                "next_kind": f"followup{len(outs)}",
                "last_sent_at": last["sent_at"],
            })
    return due


# ------------------------------------------------------------ reply tracking

# Keyword rules, checked in priority order. Interview and assessment beat
# rejection because a mail can mention both ("not moving forward" plus a
# link is still a rejection, but "schedule" plus "assessment" is live).
# Order below is deliberate: strong live signals first.
CLASSIFY_RULES = [
    ("interview", [
        "schedule a call", "schedule an interview", "book a time",
        "phone screen", "video call", "meet with", "calendar invite",
        "availability", "next steps", "move forward with you",
        "would like to speak", "chat with our team", "onsite", "on-site",
    ]),
    ("assessment", [
        "coding challenge", "take-home", "take home", "assessment",
        "hackerrank", "codility", "codesignal", "complete the exercise",
        "technical exercise", "online test",
    ]),
    ("rejection", [
        "not moving forward", "decided to move forward with other",
        "other candidates", "not selected", "unfortunately",
        "will not be proceeding", "no longer under consideration",
        "position has been filled", "keep your resume on file",
        "not a fit at this time",
    ]),
]


def classify_reply(subject, body):
    """Classify one inbound email. Returns interview/assessment/rejection/other."""
    text = f"{subject or ''}\n{body or ''}".lower()
    for label, phrases in CLASSIFY_RULES:
        if any(p in text for p in phrases):
            return label
    return "other"


def record_reply(conn, person_profile, company, subject, body, thread_id=None):
    """Store an inbound reply, classify it, and write an alert row.

    The daily mailbox check (design in README) finds candidate mails via
    Gmail search, then calls this for each new one. the owner and the friend
    get told from the alerts table: interview and assessment are urgent,
    rejection is a same-day FYI, other is a quiet log entry.
    """
    label = classify_reply(subject, body)
    cur = conn.execute(
        "INSERT INTO messages (person_profile, company, direction, kind,"
        " thread_id, subject, status, classification, created_at)"
        " VALUES (?,?,'inbound','reply',?,?,'received',?,?)",
        (person_profile, company, thread_id, subject, label, now_iso()),
    )
    msg_id = cur.lastrowid
    summaries = {
        "interview": f"{company} replied: looks like an interview step. Subject: {subject}",
        "assessment": f"{company} replied: assessment or coding challenge. Subject: {subject}",
        "rejection": f"{company} replied: rejection. Subject: {subject}",
        "other": f"{company} replied: unclassified, read it. Subject: {subject}",
    }
    conn.execute(
        "INSERT INTO alerts (person_profile, company, kind, summary, message_id, created_at)"
        " VALUES (?,?,?,?,?,?)",
        (person_profile, company, label, summaries[label], msg_id, now_iso()),
    )
    conn.commit()
    return {"message_id": msg_id, "classification": label}


def pending_alerts(conn):
    rows = conn.execute(
        "SELECT * FROM alerts WHERE delivered=0 ORDER BY created_at").fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=DEFAULT_DB)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("greenhouse-contacts", help="published emails in a Greenhouse posting")
    p.add_argument("board"); p.add_argument("job_id")

    p = sub.add_parser("guess", help="low-confidence email patterns for a named person")
    p.add_argument("name"); p.add_argument("domain")

    sub.add_parser("due-followups", help="threads owed a follow-up draft")
    sub.add_parser("alerts", help="undelivered alert rows")

    p = sub.add_parser("classify", help="classify sample reply text")
    p.add_argument("subject"); p.add_argument("body")

    args = ap.parse_args(argv)
    conn = connect(args.db)

    if args.cmd == "greenhouse-contacts":
        print(json.dumps(greenhouse_job_contacts(args.board, args.job_id), indent=2))
    elif args.cmd == "guess":
        print("LOW confidence, never auto-send:")
        for e in pattern_guesses(args.name, args.domain):
            print(" ", e)
    elif args.cmd == "due-followups":
        print(json.dumps(due_followups(conn), indent=2))
    elif args.cmd == "alerts":
        print(json.dumps(pending_alerts(conn), indent=2))
    elif args.cmd == "classify":
        print(classify_reply(args.subject, args.body))
    return 0


if __name__ == "__main__":
    sys.exit(main())
