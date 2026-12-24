#!/usr/bin/env python3
"""run_daily.py - one command for the whole daily jobs-auto loop.

Stages, in order:
  1. Scan public boards and queue new matches (engine.scan).
  2. Tailor resumes for queued ready_to_submit packets that have no
     tailored resume yet (tailor/tailor.py as a subprocess).
  3. Validate each ready packet with the submitter in dry-run mode.
     This never submits. Real submission is a separate browser step
     that runs only with recorded consent.
  4. Draft recruiter outreach for ready or applied rows that have no
     draft yet (outreach.create_draft). Drafts only, nothing is sent.
  5. Reply check stub: classify nothing, report pending alert count
     from outreach.db. The mailbox check is a separate agent step.
  6. Print a daily summary and save it under summaries/.

Usage:
  python3 run_daily.py [--profile NAME] [--dry-run] [--limit N]

--profile NAME runs one profile only. The fake EXAMPLE profile runs
only when named on purpose, same rule as engine.py.
--dry-run writes nothing except the summary file, which is marked dry
and saved as summaries/YYYY-MM-DD-dry-run.md so it never replaces a
real summary. Scan runs dry, tailoring and drafts are counted as
would-do numbers, validation still runs because it is read-only.
--limit N caps how many packets get tailored in one run.

Idempotent: a rerun queues 0 new jobs, tailors only packets still
missing a tailored resume, and drafts only rows still missing a draft.
"""
import argparse
import glob
import html
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import urllib.request
from collections import Counter
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "outreach"))
sys.path.insert(0, os.path.join(ROOT, "submitter"))

import engine
import outreach

TAILORED_DIR = os.path.join(ROOT, "tailored")
SUMMARIES_DIR = os.path.join(ROOT, "summaries")
OUTREACH_DB = os.path.join(ROOT, "outreach", "outreach.db")
UA = {"User-Agent": "jobs-auto/0.1"}


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_") or "x"


def person_slug(name):
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-") or "person"


def fetch_json(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def strip_html(text):
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", "\n", text)
    return re.sub(r"\n{2,}", "\n", text).strip()


# ------------------------------------------------------------ job descriptions

def parse_job_id(job_id, source_hint=""):
    """job_id form is source:board:id. The id part may contain colons."""
    parts = (job_id or "").split(":", 2)
    if len(parts) == 3:
        return parts[0].lower(), parts[1], parts[2]
    return (source_hint or "").lower(), "", job_id or ""


def jd_greenhouse(board, job_id):
    data = fetch_json(
        f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}")
    return data.get("title", ""), strip_html(data.get("content", ""))


def jd_lever(board, job_id):
    data = fetch_json(f"https://api.lever.co/v0/postings/{board}/{job_id}?mode=json")
    text = data.get("descriptionPlain") or strip_html(data.get("description", ""))
    for block in data.get("lists") or []:
        text += "\n" + (block.get("text") or "") + "\n" + strip_html(block.get("content", ""))
    text += "\n" + (data.get("additionalPlain") or strip_html(data.get("additional", "")))
    return data.get("text", ""), text.strip()


def jd_ashby(board, job_id):
    data = fetch_json(f"https://api.ashbyhq.com/posting-api/job-board/{board}")
    for job in data.get("jobs", []):
        if str(job.get("id")) == str(job_id) or job_id in (job.get("jobUrl") or ""):
            text = job.get("descriptionPlain") or strip_html(job.get("descriptionHtml", ""))
            return job.get("title", ""), text
    raise LookupError(f"ashby job {job_id} not on board {board}")


def jd_workable(board, job_id):
    data = fetch_json(
        f"https://apply.workable.com/api/v1/widget/accounts/{board}?details=true")
    for job in data.get("jobs", []):
        keys = {str(job.get("id")), str(job.get("shortcode"))}
        if str(job_id) in keys or job_id in (job.get("url") or ""):
            text = strip_html(job.get("description", ""))
            text += "\n" + strip_html(job.get("requirements", ""))
            text += "\n" + strip_html(job.get("benefits", ""))
            return job.get("title", ""), text.strip()
    raise LookupError(f"workable job {job_id} not on board {board}")


def jd_smartrecruiters(board, job_id):
    data = fetch_json(
        f"https://api.smartrecruiters.com/v1/companies/{board}/postings/{job_id}")
    sections = ((data.get("jobAd") or {}).get("sections") or {})
    chunks = []
    for key in ("companyDescription", "jobDescription", "qualifications",
                "additionalInformation"):
        text = strip_html((sections.get(key) or {}).get("text", ""))
        if text:
            chunks.append(text)
    return data.get("name", ""), "\n\n".join(chunks)


JD_FETCHERS = {
    "greenhouse": jd_greenhouse,
    "lever": jd_lever,
    "ashby": jd_ashby,
    "workable": jd_workable,
    "smartrecruiters": jd_smartrecruiters,
}


def fetch_jd(row):
    """Return (jd_text, jd_source). Falls back to title text, honestly
    labeled, when the source has no public description or fetch fails."""
    source, board, raw_id = parse_job_id(row["job_id"], row.get("source", ""))
    fetcher = JD_FETCHERS.get(source)
    if fetcher and board and raw_id:
        try:
            title, text = fetcher(board, raw_id)
            if text and len(text) > 80:
                return f"{title or row['title']}\n\n{text}", f"{source} description"
        except Exception as e:
            fallback_note = f"title fallback ({source} fetch failed: {e})"
            return title_text(row), fallback_note
    return title_text(row), "title fallback (no description source)"


def title_text(row):
    return (f"{row['title']} at {row['company']}. "
            f"Location: {row.get('location') or 'not listed'}.")


# ------------------------------------------------------------------- tracker

def tracker_conn(dry_run):
    if dry_run and os.path.exists(engine.DB_PATH):
        conn = sqlite3.connect(f"file:{engine.DB_PATH}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return conn
    return engine.db()


def selected_people(only):
    """Profile dicts for this run. EXAMPLE only when explicitly named."""
    return engine.load_profiles(only)


def rows_for(conn, people, statuses):
    names = [p["name"] for p in people]
    if not names:
        return []
    marks = ",".join("?" * len(names))
    smarks = ",".join("?" * len(statuses))
    try:
        rows = conn.execute(
            f"SELECT * FROM applications WHERE person IN ({marks}) "
            f"AND status IN ({smarks}) ORDER BY score DESC, created_at",
            names + list(statuses)).fetchall()
    except sqlite3.Error:
        return []
    return [dict(r) for r in rows]


def resolve_path(path):
    if not path:
        return None
    return path if os.path.isabs(path) else os.path.join(ROOT, path)


def rel_path(path):
    return os.path.relpath(path, ROOT)


def packet_tailored_path(row):
    """Tailored path from tracker or packet, only if the file exists."""
    for cand in (row.get("tailored_resume_path"),):
        full = resolve_path(cand)
        if full and os.path.exists(full):
            return cand
    packet_path = resolve_path(row.get("packet_path"))
    if packet_path and os.path.exists(packet_path):
        try:
            with open(packet_path) as f:
                packet = json.load(f)
            cand = (packet.get("form_fields") or {}).get("tailored_resume_path") \
                or packet.get("tailored_resume_path")
            full = resolve_path(cand)
            if full and os.path.exists(full):
                return cand
        except (OSError, ValueError):
            pass
    return None


# -------------------------------------------------------------------- tailor

def tailor_python():
    cand = os.path.join(ROOT, "tailor", "venv", "bin", "python")
    return cand if os.path.exists(cand) else sys.executable


def resume_input(profile):
    """Return (path, kind, temp_path_or_None). Uses the real resume when
    it exists. Otherwise builds a JSON profile resume from profile
    fields only, so tailoring stays truthful and still runs."""
    resume = resolve_path(profile.get("resume_path"))
    if resume and os.path.exists(resume):
        return resume, "resume file", None
    skills = profile.get("skills") or []
    roles = ", ".join(profile.get("target_roles") or [])
    summary = " ".join(x for x in [
        f"{(profile.get('seniority') or '').title()} candidate targeting {roles}."
        if roles else "",
        f"Skills: {', '.join(skills)}." if skills else "",
    ] if x)
    doc = {
        "name": profile["name"],
        "contact": " | ".join(x for x in [profile.get("email"),
                                          profile.get("phone"),
                                          profile.get("location")] if x),
        "summary": summary,
        "skills_lines": [", ".join(skills)] if skills else [],
        "verified_skills": skills,
        "sections": [],
    }
    fd, path = tempfile.mkstemp(prefix="jobs-auto-profile-", suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(doc, f)
    return path, "profile json fallback (resume file missing)", path


def tailor_one(conn, profile, row):
    """Tailor one packet. Returns a result dict. Writes tailored files,
    updates the packet JSON and tracker.db. Never submits."""
    jd_text, jd_source = fetch_jd(row)
    out_dir = os.path.join(TAILORED_DIR, person_slug(profile["name"]))
    os.makedirs(out_dir, exist_ok=True)
    resume_path, resume_kind, temp_resume = resume_input(profile)
    jd_file = None
    try:
        fd, jd_file = tempfile.mkstemp(prefix="jobs-auto-jd-", suffix=".txt")
        with os.fdopen(fd, "w") as f:
            f.write(jd_text)
        cmd = [tailor_python(), os.path.join(ROOT, "tailor", "tailor.py"),
               "--resume", resume_path, "--jd-file", jd_file,
               "--person", profile["name"], "--company", row["company"],
               "--job-id", row["job_id"], "--jd-title", row["title"],
               "--out", out_dir]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    finally:
        for tmp in (jd_file, temp_resume):
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
    if proc.returncode != 0:
        return {"ok": False, "company": row["company"], "title": row["title"],
                "error": (proc.stderr or proc.stdout or "tailor failed")[-400:]}
    base = f"{slug(profile['name'])}_{slug(row['company'])}_{slug(row['job_id'])}"
    pdf = os.path.join(out_dir, base + ".pdf")
    if not os.path.exists(pdf):
        found = sorted(glob.glob(os.path.join(out_dir, base + "*.pdf")))
        pdf = found[0] if found else pdf
    if not os.path.exists(pdf):
        return {"ok": False, "company": row["company"], "title": row["title"],
                "error": "tailor ran but no PDF found at " + pdf}
    report = {}
    try:
        report = json.loads(proc.stdout)
    except ValueError:
        pass
    tailored_rel = rel_path(pdf)
    packet_path = resolve_path(row.get("packet_path"))
    if packet_path and os.path.exists(packet_path):
        with open(packet_path) as f:
            packet = json.load(f)
        packet.setdefault("form_fields", {})["tailored_resume_path"] = tailored_rel
        packet["tailored_resume_path"] = tailored_rel
        packet["tailored_at"] = engine.now()
        packet["tailor_jd_source"] = jd_source
        if report:
            packet["tailor_coverage"] = {
                "coverage_before_pct": report.get("coverage_before_pct"),
                "coverage_after_pct": report.get("coverage_after_pct"),
                "missing_and_not_claimed": report.get("missing_and_not_claimed", []),
            }
        with open(packet_path, "w") as f:
            json.dump(packet, f, indent=2)
    conn.execute("UPDATE applications SET tailored_resume_path=? WHERE id=?",
                 (tailored_rel, row["id"]))
    engine.log_event(conn, "tailored",
                     f"{row['company']} {row['title']} -> {tailored_rel} ({jd_source})",
                     person=profile["name"], application_id=row["id"])
    conn.commit()
    return {"ok": True, "company": row["company"], "title": row["title"],
            "path": tailored_rel, "jd_source": jd_source,
            "resume_kind": resume_kind,
            "coverage_after_pct": report.get("coverage_after_pct")}


def stage_tailor(conn, people, dry_run, limit):
    profiles = {p["name"]: p for p in people}
    rows = rows_for(conn, people, ("queued", "ready_to_submit"))
    missing, already = [], 0
    for row in rows:
        if packet_tailored_path(row):
            already += 1
        else:
            missing.append(row)
    stats = {"ready_packets": len(rows), "already_tailored": already,
             "missing": len(missing), "attempted": 0, "tailored": 0,
             "failed": 0, "skipped_limit": 0, "results": []}
    todo = missing if limit is None else missing[:limit]
    stats["skipped_limit"] = len(missing) - len(todo)
    if dry_run:
        stats["would_tailor"] = len(todo)
        return stats
    for row in todo:
        stats["attempted"] += 1
        try:
            result = tailor_one(conn, profiles[row["person"]], row)
        except Exception as e:
            result = {"ok": False, "company": row["company"],
                      "title": row["title"], "error": str(e)}
        stats["results"].append(result)
        if result["ok"]:
            stats["tailored"] += 1
        else:
            stats["failed"] += 1
    return stats


# ---------------------------------------------------------------- validation

def stage_validate(conn, people, dry_run):
    """Submitter dry-run per ready packet. Read-only, never submits.
    Real submission stays a browser step with recorded consent."""
    rows = rows_for(conn, people, ("queued", "ready_to_submit"))
    stats = {"checked": 0, "by_status": {}, "unmapped_required": 0,
             "no_packet": 0, "results": []}
    try:
        import submit as submitter_submit
    except Exception as e:
        stats["error"] = f"submitter import failed: {e}"
        return stats
    for row in rows:
        packet_path = resolve_path(row.get("packet_path"))
        if not packet_path or not os.path.exists(packet_path):
            stats["no_packet"] += 1
            continue
        stats["checked"] += 1
        try:
            result = submitter_submit.process(packet_path, for_real=False)
            status = result.get("status", "unknown")
            unmapped = result.get("unmapped_required") or []
            reason = result.get("reason", "")
        except Exception as e:
            status, unmapped, reason = "validation_error", [], str(e)
        stats["by_status"][status] = stats["by_status"].get(status, 0) + 1
        stats["unmapped_required"] += len(unmapped)
        stats["results"].append({
            "company": row["company"], "title": row["title"],
            "status": status, "unmapped": len(unmapped), "reason": reason})
    return stats


# ------------------------------------------------------------------ outreach

def outreach_conn(dry_run):
    """Real connection, or read-only in dry-run. None when no db yet
    and this is a dry run, so a dry run creates no file."""
    if dry_run:
        if not os.path.exists(OUTREACH_DB):
            return None
        conn = sqlite3.connect(f"file:{OUTREACH_DB}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return conn
    return outreach.connect(OUTREACH_DB)


def profile_id(profile):
    stem = (profile.get("_file") or "").rsplit(".json", 1)[0]
    return slug(stem or profile["name"].split()[0])


def has_draft(oconn, pid, row):
    if oconn is None:
        return False
    try:
        found = oconn.execute(
            "SELECT COUNT(*) c FROM messages WHERE person_profile=? "
            "AND direction='outbound' AND kind='initial' "
            "AND (job_url=? OR (company=? AND job_title=?))",
            (pid, row["url"], row["company"], row["title"])).fetchone()
    except sqlite3.Error:
        return False
    return bool(found and found["c"])


def published_contact(row):
    """A recruiting inbox the company itself published, or None.
    Greenhouse postings only for now. Pattern guesses are never used."""
    source, board, raw_id = parse_job_id(row["job_id"], row.get("source", ""))
    if source != "greenhouse" or not board or not raw_id:
        return None
    try:
        info = outreach.greenhouse_job_contacts(board, raw_id)
    except Exception:
        return None
    emails = info.get("published_emails") or []
    if not emails:
        return None
    return {"name": None, "email": emails[0], "confidence": "high",
            "source": "greenhouse posting", "role": "recruiting inbox"}


def outreach_profile(profile, row):
    skills = profile.get("skills") or []
    roles = profile.get("target_roles") or []
    proofs = []
    if skills:
        proofs.append("Hands-on experience with " + ", ".join(skills[:4]))
    if roles:
        proofs.append(f"Background aimed at {roles[0]} work"
                      + (f" at {profile['seniority']} level"
                         if profile.get("seniority") else ""))
    tailored = packet_tailored_path(row)
    return {
        "id": profile_id(profile),
        "name": profile["name"],
        "proof_points": proofs,
        "contact_line": " | ".join(x for x in [
            profile.get("email"), profile.get("phone"),
            profile.get("linkedin_url")] if x),
        "resume_path": tailored or profile.get("resume_path") or "",
        # Hard off in the daily loop. Sending needs the friend mailbox
        # plus recorded send consent, handled outside run_daily.
        "mailbox_connected": False,
        "send_consent": False,
    }


def stage_outreach(conn, people, dry_run):
    profiles = {p["name"]: p for p in people}
    rows = rows_for(conn, people, ("ready_to_submit", "applied", "submitted"))
    stats = {"eligible": len(rows), "already_drafted": 0, "created": 0,
             "published_inbox": 0, "no_contact_placeholder": 0,
             "by_status": {}, "results": []}
    oconn = outreach_conn(dry_run)
    try:
        todo = []
        for row in rows:
            pid = profile_id(profiles[row["person"]])
            if has_draft(oconn, pid, row):
                stats["already_drafted"] += 1
            else:
                todo.append(row)
        if dry_run:
            stats["would_create"] = len(todo)
            return stats
        for row in todo:
            profile = profiles[row["person"]]
            oprofile = outreach_profile(profile, row)
            contact = published_contact(row)
            if contact:
                stats["published_inbox"] += 1
                contact["id"] = outreach.add_contact(
                    oconn, oprofile["id"], row["company"], contact["name"],
                    contact["role"], contact["email"], contact["source"],
                    contact["confidence"])
            else:
                # Honest placeholder: no published inbox found. The draft
                # says To: (no email) and stays a draft for a human.
                stats["no_contact_placeholder"] += 1
                contact = {"name": None, "email": None, "id": None,
                           "confidence": "none"}
            # One folder per application, so same-company drafts written
            # in the same second never overwrite each other.
            drafts_dir = os.path.join(
                ROOT, "outreach", "drafts", oprofile["id"], slug(row["job_id"]))
            draft = outreach.create_draft(
                oconn, oprofile, row["company"], row["title"], row["url"],
                contact, kind="initial", drafts_dir=drafts_dir)
            stats["created"] += 1
            stats["by_status"][draft["status"]] = \
                stats["by_status"].get(draft["status"], 0) + 1
            stats["results"].append({
                "company": row["company"], "title": row["title"],
                "status": draft["status"],
                "contact": contact.get("email") or "no contact placeholder",
                "path": rel_path(draft["path"])})
    finally:
        if oconn is not None:
            oconn.close()
    return stats


# -------------------------------------------------------------------- replies

def stage_replies(dry_run):
    """Stub by design. Classifies nothing, reads no mailbox. Reports
    pending alerts already in outreach.db. The real mailbox check is
    an agent step with the friend mailbox connected."""
    stats = {"pending_alerts": 0, "by_kind": {},
             "note": "stub: no mailbox read, nothing classified"}
    oconn = outreach_conn(dry_run)
    if oconn is None:
        return stats
    try:
        if dry_run:
            try:
                rows = oconn.execute(
                    "SELECT kind, COUNT(*) c FROM alerts WHERE delivered=0 "
                    "GROUP BY kind").fetchall()
                stats["by_kind"] = {r["kind"]: r["c"] for r in rows}
                stats["pending_alerts"] = sum(stats["by_kind"].values())
            except sqlite3.Error:
                pass
        else:
            alerts = outreach.pending_alerts(oconn)
            stats["pending_alerts"] = len(alerts)
            stats["by_kind"] = dict(Counter(a["kind"] for a in alerts))
    finally:
        oconn.close()
    return stats


# -------------------------------------------------------------------- summary

def build_summary(date_str, only, dry_run, limit, scan_stats, tailor_stats,
                  validate_stats, outreach_stats, reply_stats, queue_counts):
    lines = []
    lines.append(f"## Run {datetime.now(timezone.utc).isoformat(timespec='seconds')}"
                 + (" (dry run)" if dry_run else ""))
    lines.append("")
    lines.append(f"- Date: {date_str}")
    lines.append(f"- Profile filter: {only or 'all real profiles'}")
    lines.append(f"- Dry run: {'yes, nothing written except this summary' if dry_run else 'no'}")
    lines.append(f"- Tailor limit: {limit if limit is not None else 'none'}")
    lines.append("")
    lines.append("### 1. Scan")
    lines.append(f"- Profiles scanned: {len(scan_stats['profiles'])}"
                 + (f" ({', '.join(scan_stats['profiles'])})"
                    if scan_stats["profiles"] else ""))
    lines.append(f"- Jobs fetched: {scan_stats['jobs_fetched']}")
    lines.append(f"- Board errors: {len(scan_stats['board_errors'])}")
    for err in scan_stats["board_errors"][:8]:
        lines.append(f"  - {err}")
    lines.append(f"- New matches at or above min score: {scan_stats['matches']}")
    lines.append(f"- Queued new: {scan_stats['queued']}"
                 + (" (would queue, dry run)" if dry_run else ""))
    for p in scan_stats["per_profile"]:
        lines.append(f"  - {p['person']}: {p['matches']} matches, "
                     f"{p['queued']} queued, cap {p['daily_apply_cap']}/day, "
                     f"{p['queued_today_before']} already queued today")
    lines.append("")
    lines.append("### 2. Tailor")
    lines.append(f"- Ready packets: {tailor_stats['ready_packets']}")
    lines.append(f"- Already tailored: {tailor_stats['already_tailored']}")
    lines.append(f"- Missing tailored resume: {tailor_stats['missing']}")
    if dry_run:
        lines.append(f"- Would tailor: {tailor_stats.get('would_tailor', 0)}")
    else:
        lines.append(f"- Attempted: {tailor_stats['attempted']}")
        lines.append(f"- Tailored: {tailor_stats['tailored']}")
        lines.append(f"- Failed: {tailor_stats['failed']}")
    lines.append(f"- Skipped by limit: {tailor_stats['skipped_limit']}")
    for r in tailor_stats["results"]:
        if r["ok"]:
            cov = r.get("coverage_after_pct")
            lines.append(f"  - {r['company']} - {r['title']}: {r['path']} "
                         f"({r['jd_source']}, {r['resume_kind']}"
                         + (f", coverage after {cov}%" if cov is not None else "")
                         + ")")
        else:
            lines.append(f"  - {r['company']} - {r['title']}: FAILED {r['error']}")
    lines.append("")
    lines.append("### 3. Submitter dry-run validation (never submits)")
    if validate_stats.get("error"):
        lines.append(f"- Error: {validate_stats['error']}")
    lines.append(f"- Packets checked: {validate_stats['checked']}")
    lines.append(f"- Packets missing on disk: {validate_stats['no_packet']}")
    for status, count in sorted(validate_stats["by_status"].items()):
        lines.append(f"- {status}: {count}")
    lines.append(f"- Unmapped required questions total: "
                 f"{validate_stats['unmapped_required']}")
    for r in validate_stats["results"]:
        extra = f", {r['unmapped']} unmapped required" if r["unmapped"] else ""
        reason = f" ({r['reason']})" if r.get("reason") else ""
        lines.append(f"  - {r['company']} - {r['title']}: {r['status']}{extra}{reason}")
    lines.append("- Real submission is a separate browser step with recorded consent.")
    lines.append("")
    lines.append("### 4. Outreach drafts (nothing sent)")
    lines.append(f"- Eligible ready/applied rows: {outreach_stats['eligible']}")
    lines.append(f"- Already had a draft: {outreach_stats['already_drafted']}")
    if dry_run:
        lines.append(f"- Would create drafts: {outreach_stats.get('would_create', 0)}")
    else:
        lines.append(f"- Drafts created: {outreach_stats['created']}")
        lines.append(f"- Published inbox contacts: {outreach_stats['published_inbox']}")
        lines.append(f"- No-contact placeholders: "
                     f"{outreach_stats['no_contact_placeholder']}")
        for status, count in sorted(outreach_stats["by_status"].items()):
            lines.append(f"- Draft status {status}: {count}")
    for r in outreach_stats["results"]:
        lines.append(f"  - {r['company']} - {r['title']}: {r['status']}, "
                     f"{r['contact']}, {r['path']}")
    lines.append("")
    lines.append("### 5. Reply check (stub)")
    lines.append(f"- Pending alerts in outreach.db: {reply_stats['pending_alerts']}")
    for kind, count in sorted(reply_stats["by_kind"].items()):
        lines.append(f"  - {kind}: {count}")
    lines.append(f"- Note: {reply_stats['note']}.")
    lines.append("")
    lines.append("### Queue totals after this run")
    if queue_counts:
        for (person, status), count in sorted(queue_counts.items()):
            lines.append(f"- {person}: {status} = {count}")
    else:
        lines.append("- No tracked applications.")
    lines.append("")
    return "\n".join(lines)


def queue_totals(conn, people):
    names = [p["name"] for p in people]
    if not names:
        return {}
    marks = ",".join("?" * len(names))
    try:
        rows = conn.execute(
            f"SELECT person, status, COUNT(*) c FROM applications "
            f"WHERE person IN ({marks}) GROUP BY person, status", names).fetchall()
    except sqlite3.Error:
        return {}
    return {(r["person"], r["status"]): r["c"] for r in rows}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--profile", help="only this profile (name or file stem). "
                    "EXAMPLE runs only when named here on purpose.")
    ap.add_argument("--dry-run", action="store_true",
                    help="write nothing except the summary, marked dry")
    ap.add_argument("--limit", type=int, default=None,
                    help="cap packets tailored in this run")
    args = ap.parse_args(argv)
    if args.limit is not None and args.limit < 0:
        ap.error("--limit must be 0 or more")

    people = selected_people(args.profile)
    scan_stats = engine.scan(only=args.profile, dry_run=args.dry_run)
    # Reload people after scan in case profiles changed on disk.
    people = selected_people(args.profile)

    conn = tracker_conn(args.dry_run)
    try:
        tailor_stats = stage_tailor(conn, people, args.dry_run, args.limit)
        validate_stats = stage_validate(conn, people, args.dry_run)
        outreach_stats = stage_outreach(conn, people, args.dry_run)
        reply_stats = stage_replies(args.dry_run)
        totals = queue_totals(conn, people)
    finally:
        conn.close()

    date_str = datetime.now().date().isoformat()
    summary = build_summary(date_str, args.profile, args.dry_run, args.limit,
                            scan_stats, tailor_stats, validate_stats,
                            outreach_stats, reply_stats, totals)
    os.makedirs(SUMMARIES_DIR, exist_ok=True)
    if args.dry_run:
        summary_path = os.path.join(SUMMARIES_DIR, f"{date_str}-dry-run.md")
        header = f"# jobs-auto daily summary {date_str} (dry run)\n\n"
        with open(summary_path, "w") as f:
            f.write(header + summary)
    else:
        summary_path = os.path.join(SUMMARIES_DIR, f"{date_str}.md")
        if os.path.exists(summary_path):
            with open(summary_path, "a") as f:
                f.write("\n" + summary)
        else:
            with open(summary_path, "w") as f:
                f.write(f"# jobs-auto daily summary {date_str}\n\n" + summary)
    print()
    print(summary)
    print(f"Summary saved: {rel_path(summary_path)}")
    if not people:
        print("No profiles matched. Nothing queued, tailored, or drafted.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
