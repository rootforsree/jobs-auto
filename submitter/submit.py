#!/usr/bin/env python3
"""Consume ready_to_submit queue packets and submit them, with safety rails.

Usage:
  python3 submit.py dry-run <queue-packet.json>     # default, sends nothing
  python3 submit.py submit  <queue-packet.json> --i-consent-checked
  python3 submit.py dry-run-all                     # every packet in ../queue

Rails, enforced in code before any send:
- Consent: profile auto_submit true AND consent_recorded_date set.
- Daily cap: profile daily_apply_cap, counted from tracker.db applied today.
- One per company per person per day, from tracker.db.
- Dedupe: tracker row for this person+job already submitted/applied = stop.
- Unknown outcome (needs_human after a send) is recorded and never retried
  automatically. A human checks first.
- Every attempt logs request manifest + response excerpt to logs/, resume
  contents redacted (only filename and byte count).
Dry-run is the default mode. Real submit needs the explicit flag above.
"""
import argparse, glob, json, os, sqlite3, sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import greenhouse
from accounts import consent_ok

TRACKER = os.path.join(ROOT, "tracker.db")
LOGS = os.path.join(HERE, "logs")


def load_profile(person):
    for path in glob.glob(os.path.join(ROOT, "profiles", "*.json")):
        with open(path) as fh:
            p = json.load(fh)
        if p.get("name") == person:
            return p, path
    return None, None


def tracker_rows(person):
    if not os.path.exists(TRACKER):
        return []
    con = sqlite3.connect(TRACKER)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "SELECT person, company, title, job_id, status, applied_at FROM applications "
            "WHERE person=?", (person,)).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.Error:
        return []
    finally:
        con.close()


def update_tracker(person, job_id, status):
    if not os.path.exists(TRACKER):
        return
    con = sqlite3.connect(TRACKER)
    now = datetime.now(timezone.utc).isoformat()
    con.execute("UPDATE applications SET status=?, applied_at=? WHERE person=? AND job_id=?",
                (status, now if status == "submitted" else None, person, job_id))
    row = con.execute("SELECT id FROM applications WHERE person=? AND job_id=?",
                      (person, job_id)).fetchone()
    con.execute("INSERT INTO events (application_id, person, kind, detail, created_at) VALUES (?,?,?,?,?)",
                (row[0] if row else None, person, f"submitter:{status}", f"{job_id} via submitter/submit.py", now))
    con.commit(); con.close()


def check_rails(profile, packet, for_real):
    """Return list of blocking reasons. Empty = clear to proceed."""
    blocks = []
    rows = tracker_rows(packet["person"])
    today = datetime.now(timezone.utc).date().isoformat()
    if for_real and not consent_ok(profile):
        blocks.append("consent gate: profile auto_submit/consent_recorded_date not set")
    for r in rows:
        if r["job_id"] == packet["job_id"] and r["status"] in ("submitted", "applied", "needs_human"):
            blocks.append(f"dedupe: tracker already has status {r['status']} for this job; "
                          "check manually, never resend blind")
    applied_today = [r for r in rows if (r.get("applied_at") or "").startswith(today)
                     and r["status"] in ("submitted", "applied")]
    cap = int(profile.get("daily_apply_cap", 10))
    if len(applied_today) >= cap:
        blocks.append(f"daily cap reached: {len(applied_today)}/{cap}")
    same_company_today = [r for r in applied_today if r["company"] == packet.get("company")]
    if same_company_today:
        blocks.append(f"rate limit: already applied to {packet.get('company')} today (max 1/day)")
    return blocks


def process(packet_path, for_real=False):
    with open(packet_path) as fh:
        packet = json.load(fh)
    profile, _ = load_profile(packet["person"])
    if profile is None:
        return {"packet": packet_path, "status": "needs_human", "reason": "profile not found"}
    board, job_id = greenhouse.parse_job_url(packet.get("url", "")) \
        or greenhouse.parse_job_url(packet.get("job_id", ""))
    if not board:
        # job_id form greenhouse:reddit:8147559
        parts = (packet.get("job_id") or "").split(":")
        if len(parts) == 3 and parts[0] == "greenhouse":
            board, job_id = parts[1], parts[2]
    if not board:
        return {"packet": packet_path, "status": "needs_human",
                "reason": "not a Greenhouse packet; submitter v1 is Greenhouse only"}
    blocks = check_rails(profile, packet, for_real)
    form = greenhouse.fetch_form(board, job_id)
    fields, files, unmapped, notes = greenhouse.map_fields(form, profile, packet)
    result = {"packet": os.path.basename(packet_path), "company": board,
              "title": form["title"], "submit_url": form["submit_url"],
              "fields": fields, "files": files, "unmapped_required": unmapped,
              "notes": notes, "rail_blocks": blocks}
    if not for_real:
        result["status"] = "dry_run_ok" if not unmapped else "dry_run_incomplete"
        result["would_send"] = ("POST multipart to submit_url with fields+files above; "
                                "captcha token cannot be minted over plain HTTP, "
                                "expect blocked_captcha on hosted boards")
        return result
    if blocks:
        result["status"] = "needs_human"; result["reason"] = "; ".join(blocks)
        return result
    if unmapped:
        result["status"] = "needs_human"
        result["reason"] = "unmapped required questions: " + "; ".join(unmapped)
        return result
    sent = greenhouse.submit(form, fields, files, base_dir=ROOT)
    result.update(sent)
    os.makedirs(LOGS, exist_ok=True)
    log_name = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{board}_{job_id}.json"
    with open(os.path.join(LOGS, log_name), "w") as fh:
        json.dump({"packet": result["packet"], "status": sent["status"],
                   "http_status": sent["http_status"], "manifest": sent["manifest"],
                   "response_excerpt": sent["response_excerpt"]}, fh, indent=2)
    result["log"] = os.path.join("logs", log_name)
    update_tracker(packet["person"], packet["job_id"], sent["status"])
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=["dry-run", "dry-run-all", "submit"])
    ap.add_argument("packet", nargs="?")
    ap.add_argument("--i-consent-checked", action="store_true",
                    help="required for submit; asserts consent was verified with the person")
    args = ap.parse_args()
    if args.mode == "dry-run-all":
        for path in sorted(glob.glob(os.path.join(ROOT, "queue", "*.json"))):
            r = process(path, for_real=False)
            print(json.dumps({k: r[k] for k in
                              ("packet", "status", "unmapped_required", "rail_blocks") if k in r}))
        return
    if not args.packet:
        ap.error("packet path required")
    if args.mode == "submit" and not args.i_consent_checked:
        print(json.dumps({"status": "needs_human",
                          "reason": "submit needs --i-consent-checked; dry-run is the default"}))
        return
    print(json.dumps(process(args.packet, for_real=args.mode == "submit"), indent=2))


if __name__ == "__main__":
    main()
