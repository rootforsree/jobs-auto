#!/usr/bin/env python3
"""Offline tests for workday.py. Fake people only, vault in /tmp.
Run: python3 tests/test_workday.py  (from submitter/)
Live listings are tested separately via the CLI, not here."""
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import workday as wd  # noqa: E402

PASS = []


def check(name, cond):
    PASS.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name)


# Tenant discovery
t = wd.resolve_tenant("NVIDIA")
check("registry resolve nvidia", t.tenant == "nvidia" and t.wd == "wd5")
t2 = wd.parse_workday_url(
    "https://adobe.wd5.myworkdayjobs.com/external_experienced/job/"
    "San-Francisco/Engineer_R123")
check("url parse adobe", t2.tenant == "adobe" and t2.site == "external_experienced")
t3 = wd.parse_workday_url(
    "https://acme.wd3.myworkdayjobs.com/en-US/AcmeCareers/job/Austin/Dev_J1")
check("url parse unknown tenant with locale",
      t3.tenant == "acme" and t3.wd == "wd3" and t3.site == "AcmeCareers")
check("non-workday url rejected",
      wd.parse_workday_url("https://boards.greenhouse.io/reddit") is None)
try:
    wd.resolve_tenant("NoSuchCompanyXYZ")
    check("unknown company raises", False)
except ValueError:
    check("unknown company raises", True)
check("cxs base shape",
      t.cxs_base == "https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/NVIDIAExternalCareerSite")
check("apply url shape",
      t.apply_url("/job/X/Dev_J1").endswith("/job/X/Dev_J1/apply"))

# Password + alias
pw = wd.generate_password()
check("password 24+ all classes",
      len(pw) >= 24 and any(c.islower() for c in pw)
      and any(c.isupper() for c in pw) and any(c.isdigit() for c in pw)
      and any(not c.isalnum() for c in pw))
check("passwords unique", wd.generate_password() != wd.generate_password())
check("alias plus addressing",
      wd.email_alias("friend@gmail.com", "nvidia") == "friend+wd-nvidia@gmail.com")
check("alias strips existing plus",
      wd.email_alias("friend+old@gmail.com", "adobe") == "friend+wd-adobe@gmail.com")

# Vault in /tmp with fake person
with tempfile.TemporaryDirectory() as td:
    vault = wd.Vault("Fake Friend", td)
    rec, fresh = vault.ensure_account(t, "fake.friend@example.com")
    check("vault record created", fresh and rec["state"] == "not_created")
    check("vault alias", rec["login_email"] == "fake.friend+wd-nvidia@example.com")
    rec2, fresh2 = vault.ensure_account(t, "fake.friend@example.com")
    check("ensure idempotent, password stable",
          not fresh2 and rec2["password"] == rec["password"])
    mode = stat.S_IMODE(os.stat(vault.path).st_mode)
    check("vault file mode 600", mode == 0o600)

    # State machine happy path
    vault.transition("nvidia", "creating", "test")
    vault.transition("nvidia", "email_verify_pending", "test")
    vault.transition("nvidia", "active", "verified")
    check("state machine to active", vault.get("nvidia")["state"] == "active")
    check("created_at set", bool(vault.get("nvidia")["created_at"]))
    try:
        vault.transition("nvidia", "email_verify_pending")
        check("invalid transition blocked", False)
    except wd.InvalidTransition:
        check("invalid transition blocked", True)

    # Session storage
    check("no session yet", not vault.session_valid("nvidia"))
    vault.store_session("nvidia", {"cookies": []}, ttl_hours=12)
    check("session valid after store", vault.session_valid("nvidia"))
    smode = stat.S_IMODE(os.stat(
        vault.get("nvidia")["session_cookie_file"]).st_mode)
    check("session file mode 600", smode == 0o600)

    # Redacted status
    status = vault.public_status()
    check("public status redacts password",
          status and "password" not in json.dumps(status))

    # Reload from disk
    vault2 = wd.Vault("Fake Friend", td)
    check("vault reload persists", vault2.get("nvidia")["state"] == "active")

    # Consent gate
    no_consent = {"name": "Fake Friend", "email": "fake.friend@example.com",
                  "auto_submit": False, "consent_recorded_date": None}
    plan = wd.creation_plan(wd.resolve_tenant("adobe"), no_consent, vault)
    check("consent gate blocks plan", plan["status"] == "needs_human")

    consent = dict(no_consent, auto_submit=True,
                   consent_recorded_date="2026-12-23")
    plan = wd.creation_plan(wd.resolve_tenant("adobe"), consent, vault)
    check("consent plan ready", plan["status"] == "plan_ready"
          and len(plan["steps"]) == 10 and plan["gmail_queries"])
    check("plan never contains password",
          vault.get("adobe")["password"] not in json.dumps(plan))
    plan2 = wd.creation_plan(t, consent, vault)
    check("active tenant short-circuits", plan2["status"] == "already_active")

    applyp = wd.apply_plan(t, consent, vault, "/job/X/Dev_J1")
    check("apply plan wizard steps",
          applyp["status"] == "plan_ready" and len(applyp["steps"]) == 7)
    applyp2 = wd.apply_plan(wd.resolve_tenant("adobe"), consent, vault,
                            "/job/X/Dev_J1")
    check("apply blocked before active",
          applyp2["status"] == "account_not_active")

# OTP extraction on sample Workday mail
code_mail = ("From: Workday <noreply@myworkday.com>\n"
             "Your verification code is 482916. It expires in 10 minutes.")
link_mail = ("Verify your account: https://nvidia.wd5.myworkdayjobs.com/"
             "verify?token=abc123 to activate your Candidate Home account.")
both_mail = code_mail + "\n" + link_mail
check("otp code extracted",
      wd.parse_verification_email(code_mail) == {"kind": "code", "code": "482916", "link": None})
check("otp link extracted",
      wd.parse_verification_email(link_mail)["kind"] == "link")
check("link wins over code", wd.parse_verification_email(both_mail)["kind"] == "link")
check("empty mail none", wd.parse_verification_email("hello")["kind"] == "none")
qs = wd.gmail_queries(t)
check("gmail queries tenant scoped",
      any("nvidia" in q for q in qs) and any("myworkday.com" in q for q in qs))

# Parse verification
profile = {"name": "Fake Friend", "email": "fake.friend@example.com",
           "phone": "+1 555-010-0000", "location": "Austin, TX",
           "current_company": "ExampleCo", "linkedin_url": ""}
clean = {"first_name": "Fake", "last_name": "Friend",
         "email": "fake.friend@example.com", "phone": "+15550100000",
         "location": "Austin TX", "current_company": "ExampleCo"}
check("clean parse no mismatches", wd.verify_parsed_fields(profile, clean) == [])
dirty = dict(clean, last_name="Freind", current_company="WrongCo")
mm = wd.verify_parsed_fields(profile, dirty)
check("dirty parse flagged field by field",
      {m["field"] for m in mm} == {"last_name", "current_company"})

failed = [n for n, ok in PASS if not ok]
print(f"\n{len(PASS) - len(failed)}/{len(PASS)} passed")
raise SystemExit(1 if failed else 0)
