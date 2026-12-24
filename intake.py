#!/usr/bin/env python3
"""intake.py: paste any job link, get a queued application packet.

  python3 intake.py <url> [--profile NAME] [--dry-run]

Works for a posting from anywhere: LinkedIn, Indeed, a company site,
any ATS. It identifies the ATS, fetches the job description, tailors
the profile resume to it (tailor/), writes a ready packet to queue/,
records the tracker row, and drafts outreach (outreach/). It never
submits and never sends; the browser step finishes submission with
recorded consent, exactly like engine-queued packets.
"""
import argparse, hashlib, json, os, sqlite3, subprocess, sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "submitter"))
sys.path.insert(0, os.path.join(ROOT, "profiles"))
import generic
from profile_schema import migrate, validate


def load_profile(name=None):
    pdir = os.path.join(ROOT, "profiles")
    if name:
        path = os.path.join(pdir, name + ".json")
    else:
        cands = [f for f in os.listdir(pdir)
                 if f.endswith(".json") and not f.startswith("EXAMPLE")
                 and "answers" not in f]
        path = os.path.join(pdir, cands[0]) if cands else \
            os.path.join(pdir, "EXAMPLE.json")
    with open(path) as fh:
        return migrate(json.load(fh)), path


def tailor_resume(profile, job, job_id):
    resume = profile.get("resume_path") or ""
    jd = (job.get("title", "") + "\n" + job.get("description_plain", ""))
    if not resume or not os.path.exists(os.path.join(ROOT, resume)) \
            and not os.path.exists(resume):
        return None, "no resume file on profile; packet queued untailored"
    jd_path = f"/tmp/intake-{job_id}.txt"
    with open(jd_path, "w") as fh:
        fh.write(jd)
    out_dir = os.path.join(ROOT, "tailored")
    os.makedirs(out_dir, exist_ok=True)
    venv_py = os.path.join(ROOT, "tailor", "venv", "bin", "python")
    py = venv_py if os.path.exists(venv_py) else sys.executable
    cmd = [py, os.path.join(ROOT, "tailor", "tailor.py"),
           "--resume", resume if os.path.isabs(resume)
           else os.path.join(ROOT, resume),
           "--jd-file", jd_path, "--out", out_dir]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        tail = (r.stdout or r.stderr).strip().splitlines()
        return out_dir, tail[-1] if tail else f"exit {r.returncode}"
    except Exception as e:
        return None, f"tailor failed: {e}"


def draft_outreach(profile, job, packet_path):
    """Best-effort draft via outreach module; never sends."""
    try:
        sys.path.insert(0, os.path.join(ROOT, "outreach"))
        import outreach
        fn = getattr(outreach, "draft_for_application", None)
        if fn is None:
            return "outreach draft skipped: no draft_for_application API"
        return str(fn(profile, job, packet_path))
    except Exception as e:
        return f"outreach draft skipped: {e}"


def intake(url, profile_name=None, dry_run=False):
    profile, profile_path = load_profile(profile_name)
    problems = validate(profile)
    form = generic.fetch_form(url)
    job = form["job"]
    if not job.get("company"):
        import re, urllib.parse
        host = urllib.parse.urlparse(form["final_url"]).netloc
        path = urllib.parse.urlparse(form["final_url"]).path
        m = re.search(r"(?:boards|job-boards)\.greenhouse\.io/([^/]+)", form["final_url"]) \
            or re.search(r"jobs\.lever\.co/([^/]+)", form["final_url"]) \
            or re.search(r"jobs\.ashbyhq\.com/([^/]+)", form["final_url"]) \
            or re.search(r"apply\.workable\.com/([^/]+)", form["final_url"]) \
            or re.search(r"jobs\.smartrecruiters\.com/([^/]+)", form["final_url"]) \
            or re.search(r"^([^.]+)\.(?:recruitee|bamboohr|teamtailor)\.com", host) \
            or re.search(r"^([^.]+)\.jobs\.personio\.", host) \
            or re.search(r"careers\.([^.]+)\.", host)
        if m:
            job["company"] = m.group(1).replace("-", " ").title()
    mapping = generic.map_fields(form, profile)
    digest = hashlib.sha1(form["final_url"].encode()).hexdigest()[:12]
    job_id = f"intake:{form['ats']}:{digest}"
    packet = {
        "source": "intake", "ats": form["ats"], "job_id": job_id,
        "person": profile.get("name"), "profile_path": profile_path,
        "company": job.get("company") or "",
        "title": job.get("title") or "",
        "location": job.get("location") or "",
        "url": form["final_url"], "apply_url": form["final_url"],
        "description_plain": job.get("description_plain", "")[:20000],
        "captcha": form["captcha"], "fields": form["fields"],
        "mapping": mapping,
        "status": "needs_browser" if form["needs_browser"]
        else "ready_to_submit",
        "auto_submit": profile.get("auto_submit", False),
        "consent_recorded_date": profile.get("consent_recorded_date"),
        "target_countries": profile.get("target_countries"),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "profile_problems": problems,
    }
    if dry_run:
        packet["dry_run"] = True
        return packet
    tailored_dir, tailor_note = tailor_resume(profile, job, digest)
    packet["tailored_resume_dir"] = tailored_dir
    packet["tailor_note"] = tailor_note
    qdir = os.path.join(ROOT, "queue")
    os.makedirs(qdir, exist_ok=True)
    packet_path = os.path.join(qdir, job_id.replace(":", "_") + ".json")
    with open(packet_path, "w") as fh:
        json.dump(packet, fh, indent=2)
    packet["packet_path"] = packet_path
    # Tracker row, same table engine uses; dedupe on person+job_id.
    db_path = os.path.join(ROOT, "tracker.db")
    if os.path.exists(db_path):
        conn = sqlite3.connect(db_path)
        try:
            cols = [r[1] for r in conn.execute(
                "PRAGMA table_info(applications)")]
            row = {"person": packet["person"], "company": packet["company"],
                   "title": packet["title"], "url": packet["url"],
                   "job_id": job_id, "source": "intake",
                   "location": packet["location"],
                   "status": packet["status"], "score": None,
                   "tailored_resume_path": tailored_dir,
                   "packet_path": packet_path,
                   "created_at": packet["created_at"],
                   "notes": f"ats={form['ats']} captcha={form['captcha']}"}
            row = {k: v for k, v in row.items() if k in cols}
            conn.execute(
                f"INSERT OR IGNORE INTO applications "
                f"({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                list(row.values()))
            conn.commit()
            packet["tracker"] = "row recorded (or already existed)"
        except Exception as e:
            packet["tracker"] = f"tracker skipped: {e}"
        finally:
            conn.close()
    packet["outreach"] = draft_outreach(profile, job, packet_path)
    with open(packet_path, "w") as fh:
        json.dump(packet, fh, indent=2)
    return packet


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("url")
    ap.add_argument("--profile")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    packet = intake(args.url, args.profile, args.dry_run)
    summary = {k: packet.get(k) for k in
               ("ats", "company", "title", "location", "status", "captcha",
                "job_id", "packet_path", "tracker", "outreach",
                "tailor_note", "profile_problems")}
    summary["fields_found"] = len(packet["fields"])
    summary["mapped"] = len(packet["mapping"]["mapped"])
    summary["unmapped_required"] = len(packet["mapping"]["unmapped_required"])
    summary["jd_chars"] = len(packet["description_plain"])
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
