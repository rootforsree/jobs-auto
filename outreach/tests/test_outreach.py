#!/usr/bin/env python3
"""End-to-end test: fake profile, one real Greenhouse company, drafts only.

Nothing is sent. The real-company step only reads a public Greenhouse
posting to see whether it publishes a contact email.
Run: python3 tests/test_outreach.py
"""
import json
import os
import sys
import urllib.request
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import outreach as o

FAKE_PROFILE = {
    "id": "friend-test",
    "name": "Test Friend",
    "proof_points": [
        "Built React dashboards used by 40k monthly users at a fintech startup",
        "Cut page load time 55% by code-splitting and image work",
    ],
    "contact_line": "test.friend@example.com | Austin, TX",
    "resume_path": "/tmp/test-friend-resume.pdf",
    "mailbox_connected": False,
    "send_consent": False,
}

SAMPLE_REPLIES = [
    ("Next steps: Frontend Engineer",
     "Hi, the team liked your profile. Can you schedule a call this week? "
     "Please share your availability for a phone screen.", "interview"),
    ("Your application at Acme",
     "Please complete the coding challenge on HackerRank within 5 days. "
     "This assessment takes about 90 minutes.", "assessment"),
    ("Update on your application",
     "Unfortunately we decided to move forward with other candidates "
     "whose experience is closer to the role. We will keep your resume "
     "on file.", "rejection"),
    ("Thanks for applying",
     "We received your application and our team will review it. "
     "No action needed right now.", "other"),
]


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        raise SystemExit(1)


def main():
    db = "/tmp/outreach-test.db"
    if os.path.exists(db):
        os.remove(db)
    conn = o.connect(db)

    # 1. Real company, public Greenhouse data only.
    board = "reddit"
    req = urllib.request.Request(
        f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs",
        headers={"User-Agent": "jobs-auto-outreach-test/0.1"})
    with urllib.request.urlopen(req, timeout=20) as r:
        jobs = json.load(r)["jobs"]
    job = next(j for j in jobs if "front" in j["title"].lower())
    info = o.greenhouse_job_contacts(board, job["id"])
    print(f"Real posting: {info['title']} at {board}")
    print(f"Published contact emails in posting: {info['published_emails'] or 'none'}")

    # 2. Contacts: one high (published-style), one low (pattern guess).
    hi = o.add_contact(conn, FAKE_PROFILE["id"], board, "Recruiting Team",
                       "recruiter", f"recruiting@{board}.com",
                       "test fixture standing in for a published inbox", "high")
    guesses = o.pattern_guesses("Jane Recruiter", f"{board}.com")
    check("pattern guesses generated", len(guesses) == 4)
    lo = o.add_contact(conn, FAKE_PROFILE["id"], board, "Jane Recruiter",
                       "recruiter", guesses[0], "pattern guess", "low")

    # 3. Draft to high-confidence contact: no consent yet, stays draft.
    contact = dict(conn.execute("SELECT * FROM contacts WHERE id=?", (hi,)).fetchone())
    d1 = o.create_draft(conn, FAKE_PROFILE, board, job["title"],
                        job["absolute_url"], contact)
    check("draft file written", os.path.exists(d1["path"]))
    check("no consent means status draft", d1["status"] == "draft")
    check("send stub refuses draft", not o.send_stub(conn, d1["message_id"])["ok"])
    body = open(d1["path"]).read()
    check("draft has both proof points", "40k monthly users" in body and "55%" in body)

    # 4. Same profile with mailbox + consent: ready_to_send, still not sent.
    ready_profile = dict(FAKE_PROFILE, mailbox_connected=True, send_consent=True)
    d2 = o.create_draft(conn, ready_profile, board, job["title"],
                        job["absolute_url"], contact)
    check("consent means ready_to_send", d2["status"] == "ready_to_send")
    stub = o.send_stub(conn, d2["message_id"])
    check("send stub returns payload, sends nothing",
          stub["ok"] and stub["payload"]["to"] == contact["email"])
    row = conn.execute("SELECT status, sent_at FROM messages WHERE id=?",
                       (d2["message_id"],)).fetchone()
    check("row not marked sent", row["status"] == "ready_to_send" and row["sent_at"] is None)

    # 5. Low-confidence contact is blocked even with consent.
    lo_contact = dict(conn.execute("SELECT * FROM contacts WHERE id=?", (lo,)).fetchone())
    d3 = o.create_draft(conn, ready_profile, board, job["title"],
                        job["absolute_url"], lo_contact)
    check("low confidence blocked", d3["status"] == "blocked_low_confidence")
    check("send stub refuses low confidence",
          not o.send_stub(conn, d3["message_id"])["ok"])

    # 6. Follow-up cadence: fake a sent initial 8 calendar days ago.
    sent_day = date.today() - timedelta(days=8)
    conn.execute("UPDATE messages SET status='sent', sent_at=? WHERE id=?",
                 (sent_day.isoformat(), d2["message_id"]))
    conn.commit()
    due = o.due_followups(conn)
    check("followup1 due after 5+ business days",
          len(due) == 1 and due[0]["next_kind"] == "followup1")

    # A reply kills the follow-up.
    r = o.record_reply(conn, FAKE_PROFILE["id"], board,
                       "Re: your application",
                       "Thanks, can you schedule a call Thursday?",
                       thread_id=due[0]["thread_id"])
    check("reply classified interview", r["classification"] == "interview")
    check("no follow-up after reply", o.due_followups(conn) == [])

    # 7. Classifier on all samples.
    for subject, text, want in SAMPLE_REPLIES:
        got = o.classify_reply(subject, text)
        check(f"classify {want}", got == want)

    # 8. Alerts written.
    alerts = o.pending_alerts(conn)
    check("alert rows exist", len(alerts) >= 1)
    print("Alerts:", [a["kind"] for a in alerts])
    print("\nAll outreach tests passed. Drafts only, nothing sent.")
    print("Sample draft:", d1["path"])


if __name__ == "__main__":
    main()
