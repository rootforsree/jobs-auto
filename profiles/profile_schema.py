#!/usr/bin/env python3
"""Universal profile schema v2 for jobs-auto: any person, any country.

v1 profiles (flat US-centric fields) keep working untouched. migrate()
upgrades a v1 dict to v2 in memory; nothing on disk is rewritten unless
the caller saves it. A citizen applying at home needs zero immigration
fields: citizenships + country_of_residence + target_countries is enough
and work_authorization defaults to authorized in citizenship countries.

visa_status is free-form per country, examples:
  US: citizen, permanent_resident, stem_opt, opt, h1b_new, h1b_transfer,
      h4_ead, l1, tn, j1, f1, needs_sponsorship, other
  GB: citizen, settled_status, skilled_worker, graduate_visa, youth_mobility
  CA: citizen, permanent_resident, pgwp, express_entry, lmia_work_permit
  DE: citizen, eu_citizen, blue_card, opportunity_card, job_seeker
  IN: citizen, oci, employment_visa
  AU: citizen, permanent_resident, 482_tss, 485_graduate, 189_190
  AE: citizen, golden_visa, employment_visa, green_visa
  SG: citizen, permanent_resident, employment_pass, s_pass, one_pass
Any other string is accepted; packs and filters match known values and
treat unknown values as "ask the human", never as a silent no.
"""
import copy

SCHEMA_VERSION = 2

V2_DEFAULTS = {
    "schema_version": 2,
    "country_of_residence": "",          # ISO 3166-1 alpha-2, e.g. "US"
    "target_countries": [],              # ["US", "CA", "GB"]
    "citizenships": [],                  # ["IN"] or ["US", "CA"]
    # Per target country: {"US": {"status": "stem_opt",
    #   "authorized": true, "sponsorship_needed": true,
    #   "valid_until": "2027-06-01", "notes": ""}}
    "work_authorization": {},
    "languages": [{"language": "en", "level": "professional"}],
    "salary": {"currency": "USD", "min": None, "period": "year",
               "notes": ""},
    "remote": {"remote_ok": True, "hybrid_ok": True, "onsite_ok": True,
               "timezone": "", "max_timezone_diff_hours": None,
               "relocate_countries": []},
    "resume_locale": "",                 # country pack code for conventions
}

# v1 fields that stay at top level in v2 (engine, tailor, outreach read them)
V1_FIELDS = ["name", "email", "phone", "location", "locations",
             "target_roles", "seniority", "skills", "skip_words",
             "daily_apply_cap", "min_score", "auto_submit",
             "consent_recorded_date", "sponsorship_needed", "visa_status",
             "work_auth", "resume_path", "current_company", "hear_about_us",
             "linkedin_url", "github_url", "notice_period", "relocation",
             "remote_preference", "salary_expectation"]


def _guess_country(profile):
    loc = (profile.get("location") or "").lower()
    locs = " ".join(profile.get("locations") or []).lower()
    text = loc + " " + locs
    for code, hints in [("US", ["remote us", "austin", ", tx", "usa",
                                "united states"]),
                        ("IN", ["india", "hyderabad", "bangalore", "bengaluru",
                                "pune", "mumbai", "delhi", "chennai"]),
                        ("GB", ["london", "united kingdom", "remote uk"]),
                        ("CA", ["toronto", "vancouver", "canada", "remote ca"]),
                        ("DE", ["berlin", "munich", "germany", "deutschland"]),
                        ("AU", ["sydney", "melbourne", "australia"]),
                        ("AE", ["dubai", "abu dhabi", "uae"]),
                        ("SG", ["singapore"])]:
        if any(h in text for h in hints):
            return code
    return ""


def migrate(profile):
    """Return a v2 copy of any profile dict. Idempotent."""
    p = copy.deepcopy(profile)
    if p.get("schema_version") == 2 and "work_authorization" in p:
        return p
    for k, v in V2_DEFAULTS.items():
        p.setdefault(k, copy.deepcopy(v))
    p["schema_version"] = 2
    country = p.get("country_of_residence") or _guess_country(p) or "US"
    p["country_of_residence"] = country
    if not p["target_countries"]:
        p["target_countries"] = [country]
    if not p["resume_locale"]:
        p["resume_locale"] = country
    # Legacy single-country auth becomes the per-country entry.
    if not p["work_authorization"]:
        status = p.get("visa_status") or (
            "citizen" if not p.get("sponsorship_needed") else "other")
        p["work_authorization"] = {country: {
            "status": status,
            "authorized": bool(p.get("work_auth")) or status == "citizen",
            "sponsorship_needed": bool(p.get("sponsorship_needed")),
            "valid_until": None,
            "notes": p.get("work_auth", ""),
        }}
    # Citizens get authorized entries for every citizenship country.
    for c in p["citizenships"]:
        existing = p["work_authorization"].get(c)
        if not existing or existing.get("status") in ("other", "unknown"):
            p["work_authorization"][c] = {
                "status": "citizen", "authorized": True,
                "sponsorship_needed": False, "valid_until": None,
                "notes": ""}
    return p


def auth_for(profile, country):
    """Work authorization entry for a target country, or a safe unknown."""
    p = migrate(profile)
    entry = p["work_authorization"].get(country)
    if entry:
        return entry
    if country in p["citizenships"]:
        return {"status": "citizen", "authorized": True,
                "sponsorship_needed": False, "valid_until": None,
                "notes": "citizenship"}
    return {"status": "unknown", "authorized": False,
            "sponsorship_needed": True, "valid_until": None,
            "notes": "not in profile; ask the human before applying"}


def validate(profile):
    """Return list of problems; empty means usable. Never raises."""
    p = migrate(profile)
    problems = []
    for field in ("name", "email", "target_roles"):
        if not p.get(field):
            problems.append(f"missing {field}")
    if p.get("auto_submit") and not p.get("consent_recorded_date"):
        problems.append("auto_submit true but no consent_recorded_date")
    for c in p["target_countries"]:
        if len(c) != 2 or not c.isalpha() or c != c.upper():
            problems.append(f"target country {c!r} is not ISO alpha-2")
    return problems


if __name__ == "__main__":
    import json, sys
    data = json.load(open(sys.argv[1])) if len(sys.argv) > 1 else {}
    out = migrate(data)
    print(json.dumps(out, indent=2))
    print("problems:", validate(out), file=sys.stderr)
