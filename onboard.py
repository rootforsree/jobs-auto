#!/usr/bin/env python3
"""onboard.py - create a job-seeker profile for jobs-auto.

Interactive:      python3 onboard.py
Non-interactive:  python3 onboard.py --answers answers.json
                  (JSON with the same keys as profiles/EXAMPLE.json;
                   missing keys fall back to defaults, consent must be explicit)

Writes profiles/<firstname>.json next to this script, plus the answer
bank at profiles/<firstname>.answers.json (current company, how you
heard about the job, LinkedIn, GitHub, notice period, relocation, and
remote preference). Never submits anything. Consent answers are
recorded with today's date.
"""
import argparse, json, os, re, sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILES = os.path.join(HERE, "profiles")

DEFAULTS = {
    "target_roles": ["software engineer"],
    "locations": ["remote us"],
    "seniority": "mid",
    "skills": [],
    "skip_words": ["intern", "manager", "director", "staff", "principal"],
    "daily_apply_cap": 10,
    "min_score": 4,
    "auto_submit": False,
    "sponsorship_needed": False,
    "visa_status": "other",
    "work_auth": "",
    "resume_path": "",
    "phone": "",
    "location": "",
    "current_company": "",
    "hear_about_us": "Company careers page",
    "linkedin_url": "",
    "github_url": "",
    "notice_period": "",
    "relocation": False,
    "remote_preference": "",
    "salary_expectation": "",
    # Universal v2: any person, any country. Citizens at home leave
    # visa fields blank; immigration questions only matter when the
    # target country is not a citizenship country.
    "country_of_residence": "",
    "target_countries": [],
    "citizenships": [],
    "work_authorization": {},
    "languages": [{"language": "en", "level": "professional"}],
    "salary": {"currency": "USD", "min": None, "period": "year", "notes": ""},
    "remote": {"remote_ok": True, "hybrid_ok": True, "onsite_ok": True,
               "timezone": "", "max_timezone_diff_hours": None,
               "relocate_countries": []},
    "resume_locale": "",
}

CONSENT_TEXT = (
    "Auto-submit means this system sends job applications under your name "
    "without asking you each time, up to your daily cap. You can turn it "
    "off any time by setting auto_submit to false in your profile. "
    "Say yes only if you understand and agree."
)

def ask(prompt, default=""):
    suffix = f" [{default}]" if default else ""
    val = input(f"{prompt}{suffix}: ").strip()
    return val or default

def ask_list(prompt, default):
    raw = ask(prompt + " (comma separated)", ", ".join(default))
    return [x.strip().lower() for x in raw.split(",") if x.strip()]

def ask_yes(prompt, default=False):
    raw = ask(prompt + " (yes/no)", "yes" if default else "no").lower()
    return raw in ("yes", "y", "true")

def interactive():
    print("jobs-auto onboarding. Plain questions, about two minutes.\n")
    a = {}
    a["name"] = ask("Your full name")
    a["email"] = ask("Email for applications")
    a["phone"] = ask("Phone")
    a["location"] = ask("Where you live (city, country)")
    a["country_of_residence"] = ask(
        "Country of residence code (US, IN, GB, CA, DE, AU, AE, SG, or any ISO code)", "US").upper()
    a["citizenships"] = [c.strip().upper() for c in ask(
        "Citizenship country codes, comma separated", a["country_of_residence"]).split(",") if c.strip()]
    a["target_countries"] = [c.strip().upper() for c in ask(
        "Target countries for jobs, comma separated", a["country_of_residence"]).split(",") if c.strip()]
    immigrant = any(c not in a["citizenships"] for c in a["target_countries"])
    if immigrant:
        a["work_auth"] = ask("Work authorization in target country")
        a["sponsorship_needed"] = ask_yes("Do you need visa sponsorship now or later?")
        a["visa_status"] = ask(
            "Visa status (stem_opt, h1b_transfer, skilled_worker, pgwp, blue_card, other)", "other")
    else:
        a["work_auth"] = "Citizen, authorized to work"
        a["sponsorship_needed"] = False
        a["visa_status"] = "citizen"
    a["target_roles"] = ask_list("Target job titles", DEFAULTS["target_roles"])
    a["locations"] = ask_list("Where you will work (example: austin, remote us)", DEFAULTS["locations"])
    a["seniority"] = ask("Seniority (junior/mid/senior)", "mid")
    a["skills"] = ask_list("Your real skills, only ones you can defend in an interview", [])
    a["resume_path"] = ask("Path to your base resume PDF")
    a["current_company"] = ask("Current company (blank if none)")
    a["hear_about_us"] = ask("How did you hear about jobs (example: Company careers page)",
                             DEFAULTS["hear_about_us"])
    a["linkedin_url"] = ask("LinkedIn URL (blank if none)")
    a["github_url"] = ask("GitHub URL (blank if none)")
    a["notice_period"] = ask("Notice period (example: 2 weeks, blank if not sure)")
    a["relocation"] = ask_yes("Are you willing to relocate?")
    a["remote_preference"] = ask("Remote preference (example: Remote US, hybrid Austin)",
                                 "Remote US")
    cap = ask("Max applications per day", "10")
    a["daily_apply_cap"] = int(cap) if cap.isdigit() else 10
    print("\n" + CONSENT_TEXT)
    a["auto_submit"] = ask_yes("Turn auto-submit ON?")
    return a

def build_profile(answers):
    # A nested "answers" dict in the input counts as top-level answers.
    merged = dict(answers)
    if isinstance(answers.get("answers"), dict):
        for k, v in answers["answers"].items():
            merged.setdefault(k, v)
    if merged.get("how_heard") and not merged.get("hear_about_us"):
        merged["hear_about_us"] = merged["how_heard"]
    if merged.get("work_authorization") and not merged.get("work_auth"):
        merged["work_auth"] = merged["work_authorization"]
    p = dict(DEFAULTS)
    p.update({k: v for k, v in merged.items() if k in DEFAULTS or k in ("name", "email")})
    if not p.get("name") or not p.get("email"):
        sys.exit("name and email are required")
    # visa_status is free-form per country (stem_opt, skilled_worker,
    # pgwp, blue_card, citizen, ...); unknown values are kept, not erased.
    p["visa_status"] = str(p.get("visa_status") or "other")
    p["daily_apply_cap"] = max(1, min(int(p["daily_apply_cap"]), 50))
    p["relocation"] = bool(p.get("relocation"))
    p["consent_recorded_date"] = date.today().isoformat() if p["auto_submit"] else None
    sys.path.insert(0, PROFILES)
    from profile_schema import migrate
    return migrate(p)

def build_answers(answers, profile):
    """The answer bank file written beside the profile. Safe defaults:
    EEO decline on, relocation off, salary blank with a do-not-invent
    note. Nothing here is guessed about the person."""
    nested = answers.get("answers") if isinstance(answers.get("answers"), dict) else {}
    def pick(key, fallback=""):
        for src in (answers, nested):
            if src.get(key) not in (None, ""):
                return src[key]
        return fallback
    heard = pick("hear_about_us") or pick("how_heard") or profile.get("hear_about_us", "")
    return {
        "work_authorization": pick("work_authorization") or profile.get("work_auth", ""),
        "sponsorship_needed": bool(profile.get("sponsorship_needed")),
        "salary_expectation": pick("salary_expectation", profile.get("salary_expectation", "")),
        "salary_expectation_note": (
            "Do not invent a salary number. If salary_expectation is set, "
            "use it exactly as written. If it is blank and a form requires "
            "a number, leave that application for human review."),
        "notice_period": pick("notice_period", profile.get("notice_period", "")),
        "how_heard": heard,
        "hear_about_us": heard,
        "eeo_decline": bool(pick("eeo_decline", True)),
        "relocation": bool(profile.get("relocation")),
        "remote_preference": pick("remote_preference", profile.get("remote_preference", "")),
        "current_company": pick("current_company", profile.get("current_company", "")),
        "linkedin_url": pick("linkedin_url", profile.get("linkedin_url", "")),
        "github_url": pick("github_url", profile.get("github_url", "")),
    }

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--answers", help="JSON file with answers, for agents driving setup")
    ap.add_argument("--out", help="output profile path (default profiles/<firstname>.json)")
    args = ap.parse_args()
    if args.answers:
        with open(args.answers) as f:
            answers = json.load(f)
    else:
        answers = interactive()
    profile = build_profile(answers)
    os.makedirs(PROFILES, exist_ok=True)
    first = re.sub(r"[^a-z0-9]", "", profile["name"].split()[0].lower()) or "profile"
    out = args.out or os.path.join(PROFILES, first + ".json")
    # Answer bank sits beside the profile: <stem>.answers.json.
    stem = out[:-5] if out.endswith(".json") else out
    answers_out = stem + ".answers.json"
    profile["answers_file"] = (os.path.relpath(answers_out, HERE)
                               if os.path.abspath(answers_out).startswith(
                                   os.path.abspath(HERE) + os.sep)
                               else answers_out)
    with open(out, "w") as f:
        json.dump(profile, f, indent=2, sort_keys=True)
    with open(answers_out, "w") as f:
        json.dump(build_answers(answers, profile), f, indent=2, sort_keys=True)
    print(f"Profile written: {out}")
    print(f"Answers written: {answers_out}")
    print(f"auto_submit: {profile['auto_submit']}  daily cap: {profile['daily_apply_cap']}")
    if profile["auto_submit"]:
        print(f"Consent recorded: {profile['consent_recorded_date']}")
    else:
        print("Auto-submit is OFF. Matches will queue for your approval.")

if __name__ == "__main__":
    main()
