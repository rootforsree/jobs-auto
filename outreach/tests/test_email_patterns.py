#!/usr/bin/env python3
"""Tests for email_patterns.py. No real email is ever sent.

SMTP is mocked. MX checks are live (read-only DNS). The live SMTP
probe against gmail is attempted with a short timeout and reported,
not asserted, because port 25 egress varies by machine: on Root's VM
it times out (tested Dec 23, 2026), on a home machine it may answer.
Run: python3 tests/test_email_patterns.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import email_patterns as ep
import outreach as o


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        raise SystemExit(1)


class FakeSMTP:
    """Mock MX server. accept_set decides 250 vs 550 per address."""
    def __init__(self, accept_set, catch_all=False):
        self.accept_set = accept_set
        self.catch_all = catch_all
        self.data_called = False

    def ehlo(self, domain):
        return (250, b"hello")

    def mail(self, addr):
        return (250, b"ok")

    def rcpt(self, addr):
        if self.catch_all or addr in self.accept_set:
            return (250, b"2.1.5 ok")
        return (550, b"5.1.1 user unknown")

    def data(self, msg):  # must never be called
        self.data_called = True
        return (250, b"queued")

    def quit(self):
        pass

    def close(self):
        pass


def main():
    # 1. Pattern library size and ranking without known pairs.
    check("at least 12 patterns", len(ep.PATTERNS) >= 12)
    cands = ep.generate_candidates("Jane Recruiter", "acme.com")
    check("first.last ranks first by frequency",
          cands[0]["email"] == "jane.recruiter@acme.com")
    check("flast ranks second", cands[1]["email"] == "jrecruiter@acme.com")
    check("8 candidates by default", len(cands) == 8)

    # 2. Tricky names.
    p = ep.normalize_name("José O'Brien")
    check("accents and apostrophe stripped",
          p["first"] == "jose" and p["last"] == "obrien")
    p = ep.normalize_name("Mary-Jane Watson-Parker")
    check("hyphenated joined", p["first"] == "maryjane" and p["last"] == "watsonparker")
    check("hyphen alt segments", p["first_alt"] == "mary" and p["last_alt"] == "watson")
    cands = ep.generate_candidates("Mary-Jane Watson-Parker", "acme.com", limit=20)
    emails = [c["email"] for c in cands]
    check("hyphen variants generated",
          "maryjane.watsonparker@acme.com" in emails
          and "mary.watsonparker@acme.com" in emails)
    p = ep.normalize_name("John Q. Public Jr.")
    check("middle initial and suffix dropped",
          p["first"] == "john" and p["last"] == "public")
    p = ep.normalize_name("Ludwig van der Berg")
    check("multi-part surname", p["last"] == "berg" and p["last_alt"] == "vanderberg")
    p = ep.normalize_name("Madonna")
    check("single name still works", p["first"] == "madonna" and p["last"] == "")
    cands = ep.generate_candidates("Madonna", "acme.com")
    check("single name candidates use first-only patterns",
          cands and cands[0]["email"] == "madonna@acme.com")

    # 3. Inference from known pairs.
    inf = ep.infer_patterns([("John Smith", "john.smith@acme.com")], "acme.com")
    check("one pair infers first.last",
          [i["pattern"] for i in inf] == ["first.last"])
    inf = ep.infer_patterns([("John Smith", "jsmith@acme.com")], "acme.com")
    check("one pair infers flast", [i["pattern"] for i in inf] == ["flast"])
    inf = ep.infer_patterns(
        [("John Smith", "jsmith@acme.com"), ("Jane Doe", "jdoe@acme.com")],
        "acme.com")
    check("two pairs pin flast", [i["pattern"] for i in inf] == ["flast"])
    inf = ep.infer_patterns(
        [("John Smith", "john.smith@acme.com"), ("Jane Doe", "jdoe@acme.com")],
        "acme.com")
    check("contradictory pairs infer nothing", inf == [])
    inf = ep.infer_patterns([("John Smith", "john.smith@other.com")], "acme.com")
    check("pair at wrong domain ignored", inf == [])

    # Inferred pattern outranks frequency for a new person.
    cands = ep.generate_candidates(
        "Priya Nair", "acme.com",
        known_pairs=[("John Smith", "jsmith@acme.com")])
    check("inferred flast candidate first",
          cands[0]["email"] == "pnair@acme.com" and cands[0]["score"] >= 90)

    # 4. SMTP probe logic with mocks, including catch-all detection.
    real = FakeSMTP({"jane.recruiter@acme.com"})
    r = ep.smtp_probe("jane.recruiter@acme.com", ["mx.acme.com"],
                      smtp_factory=lambda h, p, t: real)
    check("mock accepted", r["status"] == "accepted")
    check("DATA never called", not real.data_called)
    r = ep.smtp_probe("nobody.here@acme.com", ["mx.acme.com"],
                      smtp_factory=lambda h, p, t: FakeSMTP(set()))
    check("mock rejected", r["status"] == "rejected")
    r = ep.smtp_probe("jane.recruiter@acme.com", ["mx.acme.com"],
                      smtp_factory=lambda h, p, t: FakeSMTP(set(), catch_all=True))
    check("catch-all detected via gibberish", r["status"] == "catch_all")

    def boom(h, p, t):
        raise TimeoutError("timed out")
    r = ep.smtp_probe("jane.recruiter@acme.com", ["mx.acme.com"],
                      smtp_factory=boom)
    check("unreachable MX reported blocked", r["status"] == "blocked")

    # 5. Live MX checks (read-only DNS).
    hosts, method = ep.mx_lookup("gmail.com")
    print(f"Live MX gmail.com via {method}: {hosts}")
    check("gmail MX found", any("google" in h for h in hosts))
    hosts, method = ep.mx_lookup("reddit.com")
    print(f"Live MX reddit.com via {method}: {hosts}")
    check("reddit MX found", len(hosts) >= 1)
    v = ep.verify_email("not-an-email")
    check("syntax invalid caught", v["verdict"] == "syntax_invalid")
    v = ep.verify_email("someone@this-domain-does-not-exist-zzqx.com",
                        do_smtp=False)
    check("no MX caught", v["verdict"] == "no_mx")

    # Live SMTP probe attempt, reported not asserted (port 25 varies).
    v = ep.verify_email("postmaster@gmail.com", timeout=6)
    print(f"Live SMTP probe postmaster@gmail.com: verdict={v['verdict']} "
          f"detail={v['detail']}")

    # 6. Integration with outreach contacts and confidence gates.
    db = "/tmp/email-patterns-test.db"
    if os.path.exists(db):
        os.remove(db)
    conn = o.connect(db)
    rec = ep.record_known_email(conn, "John Smith", "jsmith@acme.com",
                                "test fixture: press page")
    check("known email infers pattern",
          rec["inferred_patterns"] == ["flast"])

    # MX for acme.com may or may not resolve; use a domain with real MX
    # for the confidence path: record known pair at gmail.com instead.
    ep.record_known_email(conn, "John Smith", "jsmith@gmail.com",
                          "test fixture")
    res = ep.resolve_contact(conn, "friend-test", "gmail", "Priya Nair",
                             "recruiter", "gmail.com", do_smtp=False)
    check("inferred + MX valid = medium confidence",
          res["ok"] and res["email"] == "pnair@gmail.com"
          and res["confidence"] == "medium")
    contact = dict(conn.execute("SELECT * FROM contacts WHERE id=?",
                                (res["contact_id"],)).fetchone())
    check("contact stored medium", contact["confidence"] == "medium")

    # No known pair at domain = low, blocked by outreach gates.
    res2 = ep.resolve_contact(conn, "friend-test", "reddit", "Jane Recruiter",
                              "recruiter", "reddit.com", do_smtp=False)
    check("frequency guess stays low", res2["confidence"] == "low")

    # SMTP-verified path with mock upgrades to high.
    fake = FakeSMTP({"pnair@gmail.com"})
    res3 = ep.resolve_contact(conn, "friend-test", "gmail", "Priya Nair",
                              "recruiter", "gmail.com", do_smtp=True,
                              smtp_factory=lambda h, p, t: fake)
    check("SMTP verified = high confidence", res3["confidence"] == "high")

    # 7. Bounce handling: one fallback, then stop.
    b1 = ep.record_bounce(conn, "friend-test", "gmail", "Priya Nair",
                          "pnair@gmail.com", "flast", "gmail.com")
    check("first bounce offers one fallback",
          b1["fallback"] is not None
          and b1["fallback"]["email"] != "pnair@gmail.com")
    b2 = ep.record_bounce(conn, "friend-test", "gmail", "Priya Nair",
                          b1["fallback"]["email"],
                          b1["fallback"]["pattern"], "gmail.com")
    check("second bounce stops", b2["fallback"] is None)

    print("\nAll email pattern tests passed. No email sent.")


if __name__ == "__main__":
    main()
