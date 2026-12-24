#!/usr/bin/env python3
"""email_patterns.py - infer and verify corporate email addresses.

the owner's idea, implemented properly: companies run one email pattern
(first.last@, flast@, firstl@, ...). Learn a recruiter or hiring
manager name plus company from anywhere public (a LinkedIn profile a
human or agent read, a team page, a talk bio). Learn ANY one real
employee email at that domain from a public source (company contact
page, press release, GitHub commit email, job posting contact). Infer
the pattern from that pair, generate the person's address, then verify
before sending so outreach lands in a real inbox instead of bouncing.

Verification layers, each honest about what it proves:
  1. Syntax check. Proves shape only.
  2. Domain MX lookup. Proves the domain accepts mail somewhere.
  3. SMTP RCPT TO probe. Connects to the MX, HELO, MAIL FROM, RCPT TO,
     reads 250 (accept) vs 550 (reject), disconnects before DATA.
     Never sends a real email. A random gibberish probe detects
     catch-all domains: if gibberish also gets 250, the domain accepts
     everything and SMTP verification proves nothing there.
  4. Pattern inference from a known pair. Usually right, not certain:
     exceptions exist (name collisions get numbers, married names,
     preferred names, contractors on a different pattern).

Network reality, tested live Dec 23, 2026 on Root's VM: outbound
port 25 times out (egress proxy blocks it). MX lookup works. So on
this machine verification stops at layer 2 plus inference, and the
confidence score carries the ranking. On a user's own machine or a
small VPS with port 25 open, layer 3 runs as written. Free-tier
verification APIs are documented in the README as another fallback.

Sending rule: send to the single best candidate only. Blasting 3-4
format variants at once is spammy, hits strangers, and burns the
sender mailbox reputation. Fallback to the next candidate happens
only after a bounce, once, then stop (record_bounce).

No LinkedIn scraping. Names a human or agent read on LinkedIn are
fine as input. Automated scraping is not.
"""

import argparse
import json
import os
import random
import re
import smtplib
import socket
import string
import subprocess
import sys
import unicodedata
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import outreach as o  # noqa: E402  (contacts table, confidence gates)

# ------------------------------------------------------------ pattern library
# (pattern_id, template, global frequency weight)
# Weights are rough shares across corporate domains, for ranking when
# no known pair exists. first.last dominates, flast is second.
PATTERNS = [
    ("first.last",  "{first}.{last}",  35),
    ("flast",       "{f}{last}",       20),
    ("firstl",      "{first}{l}",       8),
    ("first_last",  "{first}_{last}",   6),
    ("first",       "{first}",          6),
    ("f.last",      "{f}.{last}",       5),
    ("last.first",  "{last}.{first}",   4),
    ("first.l",     "{first}.{l}",      4),
    ("lastf",       "{last}{f}",        3),
    ("first-last",  "{first}-{last}",   3),
    ("last",        "{last}",           2),
    ("fl",          "{f}{l}",           2),
    ("firstlast",   "{first}{last}",    2),
]
PATTERN_BY_ID = {p[0]: p for p in PATTERNS}

EMAIL_SYNTAX_RE = re.compile(
    r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ----------------------------------------------------------- name normalization

def _strip_accents(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text)
                   if not unicodedata.combining(c))


def normalize_name(name):
    """Split a display name into email-usable parts.

    Handles accents (Jose with accent -> jose), apostrophes (O'Brien ->
    obrien), hyphenated names (Mary-Jane Watson-Parker: first=maryjane
    with alt first segment mary; last=watsonparker with alt parker),
    middle names and initials (dropped, first and last kept), suffixes
    (Jr, Sr, II, III, PhD, MD dropped), and multi-part surnames
    (van der Berg -> last=berg, alt_last=vanderberg).
    Returns dict or None if fewer than 2 usable parts... a single name
    still returns with last='' so {first} patterns work.
    """
    if not name:
        return None
    raw = _strip_accents(name).lower()
    raw = raw.replace("'", "").replace(".", " ")
    tokens = [t for t in re.split(r"\s+", raw) if t]
    suffixes = {"jr", "sr", "ii", "iii", "iv", "phd", "md", "esq", "dds"}
    tokens = [t for t in tokens if t.strip("-") not in suffixes]
    if not tokens:
        return None

    def clean(tok):
        return re.sub(r"[^a-z0-9-]", "", tok)

    def joined(tok):
        return clean(tok).replace("-", "")

    def first_segment(tok):
        return clean(tok).split("-")[0]

    first_tok = tokens[0]
    result = {
        "first": joined(first_tok),
        "first_alt": first_segment(first_tok),
        "last": "",
        "last_alt": "",
        "middle": "",
    }
    if len(tokens) >= 2:
        last_tok = tokens[-1]
        result["last"] = joined(last_tok)
        result["last_alt"] = first_segment(last_tok) \
            if "-" in clean(last_tok) else ""
        # multi-part surname: van der Berg, de la Cruz
        particles = {"van", "von", "der", "de", "del", "la", "le", "bin", "al"}
        if len(tokens) >= 3 and tokens[-2] in particles:
            surname_tokens = [t for t in tokens[1:] if t in particles] + [last_tok]
            result["last_alt"] = "".join(joined(t) for t in surname_tokens)
        if len(tokens) >= 3:
            result["middle"] = joined(tokens[1])
    if not result["first"]:
        return None
    return result


def _render(template, parts):
    return template.format(
        first=parts["first"], last=parts["last"],
        f=parts["first"][:1], l=parts["last"][:1] if parts["last"] else "")


def generate_candidates(name, domain, known_pairs=None, limit=8):
    """Ranked email candidates for a person at a domain.

    known_pairs: list of (known_name, known_email) at this domain.
    When inference finds consistent pattern(s), those rank first with
    high score. Otherwise global frequency order. Hyphenated-name
    alternates (first segment only) are included at a small penalty.
    Returns list of dicts: email, pattern, score (0-100), basis.
    """
    parts = normalize_name(name)
    if not parts or not domain:
        return []
    domain = domain.lower().strip().lstrip("@")
    inferred = infer_patterns(known_pairs or [], domain)
    inferred_ids = [p["pattern"] for p in inferred]

    variants = [(parts, 0, "")]
    if parts["first_alt"] and parts["first_alt"] != parts["first"]:
        alt = dict(parts, first=parts["first_alt"])
        variants.append((alt, -6, "hyphen first segment"))
    if parts["last_alt"] and parts["last_alt"] != parts["last"]:
        alt = dict(parts, last=parts["last_alt"])
        variants.append((alt, -6, "surname variant"))

    out, seen = [], set()
    for pid, template, weight in PATTERNS:
        if "{last}" in template or "{l}" in template:
            if not parts["last"]:
                continue
        for vparts, penalty, note in variants:
            local = _render(template, vparts)
            if not local or local in seen:
                continue
            seen.add(local)
            if pid in inferred_ids:
                # inferred from a real pair: near-certain, order kept
                score = 95 - 5 * inferred_ids.index(pid) + penalty
                basis = "inferred from known pair at domain"
            else:
                score = weight + penalty
                basis = "global frequency" if not inferred_ids \
                    else "frequency fallback, pattern inferred differs"
            if note:
                basis += f" ({note})"
            out.append({"email": f"{local}@{domain}", "pattern": pid,
                        "score": max(score, 1), "basis": basis})
    out.sort(key=lambda c: -c["score"])
    return out[:limit]


# ------------------------------------------------------------- pattern inference

def infer_patterns(known_pairs, domain=None):
    """Deduce which pattern(s) explain every known (name, email) pair.

    A pattern survives only if it reproduces the local part for ALL
    pairs. One pair often leaves 1-2 survivors (jsmith fits flast
    only; john.smith fits first.last only; john fits first only).
    Two pairs usually pin it exactly. Returns survivors ranked by
    global frequency, each with the pairs it explained.
    """
    pairs = []
    for name, email in known_pairs or []:
        if not email or "@" not in email:
            continue
        local, _, dom = email.lower().partition("@")
        if domain and dom != domain.lower():
            continue
        parts = normalize_name(name)
        if parts:
            pairs.append((name, local, parts))
    if not pairs:
        return []
    survivors = []
    for pid, template, weight in PATTERNS:
        ok = True
        for _name, local, parts in pairs:
            rendered = {_render(template, parts)}
            if parts["first_alt"] != parts["first"]:
                rendered.add(_render(template, dict(parts, first=parts["first_alt"])))
            if parts["last_alt"] and parts["last_alt"] != parts["last"]:
                rendered.add(_render(template, dict(parts, last=parts["last_alt"])))
            if local not in rendered:
                ok = False
                break
        if ok:
            survivors.append({"pattern": pid, "weight": weight,
                              "explained_pairs": len(pairs)})
    survivors.sort(key=lambda s: -s["weight"])
    return survivors


# ------------------------------------------------------------------- MX lookup

def mx_lookup(domain, timeout=10):
    """MX hosts for a domain, lowest preference first.

    Order: dnspython if installed, else dig, else DNS-over-HTTPS
    (dns.google) which also dodges bogus local resolvers.
    Returns (hosts, method) or ([], reason).
    """
    domain = domain.lower().strip()
    try:
        import dns.resolver  # type: ignore
        answers = dns.resolver.resolve(domain, "MX", lifetime=timeout)
        hosts = [str(r.exchange).rstrip(".")
                 for r in sorted(answers, key=lambda r: r.preference)]
        return hosts, "dnspython"
    except ImportError:
        pass
    except Exception as e:
        return [], f"dnspython error: {e}"
    try:
        out = subprocess.run(["dig", "+short", "+time=5", "MX", domain],
                             capture_output=True, text=True, timeout=timeout)
        hosts = []
        for line in out.stdout.splitlines():
            m = re.match(r"(\d+)\s+(\S+)\.?", line.strip())
            if m:
                hosts.append((int(m.group(1)), m.group(2).rstrip(".")))
        if hosts:
            return [h for _p, h in sorted(hosts)], "dig"
    except Exception:
        pass
    try:
        url = f"https://dns.google/resolve?name={domain}&type=MX"
        req = urllib.request.Request(url, headers={"Accept": "application/dns-json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
        hosts = []
        for ans in data.get("Answer", []):
            m = re.match(r"(\d+)\s+(\S+)\.?", ans.get("data", ""))
            if m:
                hosts.append((int(m.group(1)), m.group(2).rstrip(".")))
        if hosts:
            return [h for _p, h in sorted(hosts)], "doh"
        return [], "no MX records"
    except Exception as e:
        return [], f"mx lookup failed: {e}"


# --------------------------------------------------------------- SMTP RCPT probe

def _default_smtp_factory(host, port, timeout):
    return smtplib.SMTP(host, port, timeout=timeout)


def smtp_probe(email, mx_hosts, timeout=10, smtp_factory=None,
               helo_domain="example.com", mail_from="verify@example.com"):
    """RCPT TO probe. Never sends mail: disconnects before DATA.

    Returns dict with status one of:
      accepted        250 on candidate, gibberish rejected: real inbox
      rejected        550/551/553 on candidate: address does not exist
      catch_all       candidate and gibberish both 250: proves nothing
      temp_fail       450/451 greylist or rate limit: retry later
      blocked         connection failed/timed out (port 25 egress etc)
      no_mx           no MX hosts to probe
    """
    smtp_factory = smtp_factory or _default_smtp_factory
    if not mx_hosts:
        return {"status": "no_mx", "detail": "no MX hosts"}
    domain = email.rpartition("@")[2]
    gibberish = "zzqx" + "".join(random.choices(string.ascii_lowercase, k=14)) \
        + f"@{domain}"
    last_error = None
    for host in mx_hosts[:3]:
        try:
            smtp = smtp_factory(host, 25, timeout)
        except Exception as e:
            last_error = f"{host}: {type(e).__name__} {e}"
            continue
        try:
            smtp.ehlo(helo_domain)
            smtp.mail(mail_from)
            code, msg = smtp.rcpt(email)
            msg = msg.decode(errors="replace") if isinstance(msg, bytes) else str(msg)
            if code in (250, 251):
                gcode, _gmsg = smtp.rcpt(gibberish)
                if gcode in (250, 251):
                    return {"status": "catch_all", "mx": host, "code": code,
                            "detail": "gibberish address also accepted; "
                                      "domain accepts everything"}
                return {"status": "accepted", "mx": host, "code": code,
                        "detail": msg.strip()[:200]}
            if code in (550, 551, 553, 554):
                return {"status": "rejected", "mx": host, "code": code,
                        "detail": msg.strip()[:200]}
            if code in (450, 451, 452, 421):
                return {"status": "temp_fail", "mx": host, "code": code,
                        "detail": msg.strip()[:200]}
            return {"status": "temp_fail", "mx": host, "code": code,
                    "detail": msg.strip()[:200]}
        except Exception as e:
            last_error = f"{host}: {type(e).__name__} {e}"
        finally:
            try:
                smtp.quit()
            except Exception:
                try:
                    smtp.close()
                except Exception:
                    pass
    return {"status": "blocked",
            "detail": f"could not reach any MX on port 25 ({last_error})"}


def verify_email(email, do_smtp=True, timeout=10, smtp_factory=None):
    """Layered verification. Returns verdict dict.

    verdict: verified / invalid / catch_all_unknown / mx_only /
             syntax_invalid / no_mx / temp_fail
    confidence: high / medium / low suggestion for outreach contacts,
    before pattern-inference bonus (resolve_contact applies that).
    """
    email = (email or "").strip().lower()
    if not EMAIL_SYNTAX_RE.match(email):
        return {"email": email, "verdict": "syntax_invalid",
                "confidence": "low", "detail": "bad address shape"}
    domain = email.rpartition("@")[2]
    hosts, method = mx_lookup(domain, timeout=timeout)
    if not hosts:
        return {"email": email, "verdict": "no_mx", "confidence": "low",
                "detail": method, "mx_method": method}
    result = {"email": email, "mx_hosts": hosts, "mx_method": method}
    if not do_smtp:
        result.update(verdict="mx_only", confidence="low",
                      detail="MX exists; SMTP probe skipped")
        return result
    probe = smtp_probe(email, hosts, timeout=timeout, smtp_factory=smtp_factory)
    result["smtp"] = probe
    mapping = {
        "accepted": ("verified", "high",
                     "SMTP accepted candidate, rejected gibberish"),
        "rejected": ("invalid", "low", "SMTP rejected the address"),
        "catch_all": ("catch_all_unknown", "low",
                      "catch-all domain; SMTP cannot confirm this inbox"),
        "temp_fail": ("temp_fail", "low", "greylist or rate limit; retry later"),
        "blocked": ("mx_only", "low",
                    "port 25 unreachable from here; MX valid only"),
        "no_mx": ("no_mx", "low", "no MX hosts"),
    }
    verdict, confidence, detail = mapping[probe["status"]]
    result.update(verdict=verdict, confidence=confidence, detail=detail)
    return result


# --------------------------------------------------------- storage + integration

EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS domain_patterns (
    domain TEXT NOT NULL,
    pattern TEXT NOT NULL,
    source TEXT,
    status TEXT NOT NULL DEFAULT 'inferred',  -- inferred / confirmed / wrong
    updated_at TEXT NOT NULL,
    PRIMARY KEY (domain, pattern)
);
CREATE TABLE IF NOT EXISTS known_emails (
    id INTEGER PRIMARY KEY,
    domain TEXT NOT NULL,
    name TEXT,
    email TEXT NOT NULL UNIQUE,
    source TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS email_verifications (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL,
    verdict TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bounce_attempts (
    id INTEGER PRIMARY KEY,
    person_profile TEXT NOT NULL,
    company TEXT NOT NULL,
    name TEXT,
    email TEXT NOT NULL,
    pattern TEXT,
    bounced_at TEXT NOT NULL
);
"""


def ensure_tables(conn):
    conn.executescript(EXTRA_SCHEMA)
    conn.commit()


def record_known_email(conn, name, email, source):
    """Store a publicly known employee email and infer the domain pattern."""
    ensure_tables(conn)
    email = email.strip().lower()
    domain = email.rpartition("@")[2]
    conn.execute(
        "INSERT OR IGNORE INTO known_emails (domain, name, email, source, created_at)"
        " VALUES (?,?,?,?,?)", (domain, name, email, source, now_iso()))
    pairs = [(r["name"], r["email"]) for r in conn.execute(
        "SELECT name, email FROM known_emails WHERE domain=? AND name IS NOT NULL",
        (domain,))]
    inferred = infer_patterns(pairs, domain)
    for p in inferred:
        conn.execute(
            "INSERT INTO domain_patterns (domain, pattern, source, status, updated_at)"
            " VALUES (?,?,?,'inferred',?)"
            " ON CONFLICT(domain, pattern) DO UPDATE SET updated_at=excluded.updated_at",
            (domain, p["pattern"], source, now_iso()))
    conn.commit()
    return {"domain": domain, "known_pairs": len(pairs),
            "inferred_patterns": [p["pattern"] for p in inferred]}


def known_pairs_for(conn, domain):
    ensure_tables(conn)
    return [(r["name"], r["email"]) for r in conn.execute(
        "SELECT name, email FROM known_emails WHERE domain=? AND name IS NOT NULL",
        (domain.lower(),))]


def resolve_contact(conn, person_profile, company, name, role, domain,
                    do_smtp=True, timeout=10, smtp_factory=None):
    """Best single candidate for a named person, stored as a contact.

    Confidence ladder:
      high   SMTP verified, non-catch-all.
      medium pattern inferred from a known pair at the domain + MX valid
             (SMTP blocked or catch-all does not demote this; inference
             is the evidence), or SMTP accepted on catch-all is NOT
             medium, that stays low.
      low    frequency guess only. outreach.py blocks low from sending.
    Returns the candidate dict plus contact_id and verification.
    """
    ensure_tables(conn)
    pairs = known_pairs_for(conn, domain)
    candidates = generate_candidates(name, domain, known_pairs=pairs)
    if not candidates:
        return {"ok": False, "reason": "could not build candidates from name"}
    best = candidates[0]
    verification = verify_email(best["email"], do_smtp=do_smtp,
                                timeout=timeout, smtp_factory=smtp_factory)
    conn.execute(
        "INSERT INTO email_verifications (email, verdict, detail, created_at)"
        " VALUES (?,?,?,?)",
        (best["email"], verification["verdict"], verification["detail"], now_iso()))
    conn.commit()

    inferred = best["basis"].startswith("inferred")
    mx_ok = verification["verdict"] not in ("no_mx", "syntax_invalid")
    if verification["verdict"] == "verified":
        confidence = "high"
    elif inferred and mx_ok and verification["verdict"] != "invalid":
        confidence = "medium"
    else:
        confidence = "low"
    source = (f"email_patterns: {best['basis']}; pattern {best['pattern']}; "
              f"verify {verification['verdict']}")
    contact_id = o.add_contact(conn, person_profile, company, name, role,
                               best["email"], source, confidence)
    # add_contact is INSERT OR IGNORE: refresh confidence on re-resolve
    conn.execute("UPDATE contacts SET confidence=?, source=? WHERE id=?",
                 (confidence, source, contact_id))
    conn.commit()
    return {"ok": True, "contact_id": contact_id, "email": best["email"],
            "pattern": best["pattern"], "score": best["score"],
            "basis": best["basis"], "confidence": confidence,
            "verification": verification, "alternatives": candidates[1:5]}


def record_bounce(conn, person_profile, company, name, email, pattern, domain):
    """A sent email bounced. Mark pattern wrong, offer ONE fallback.

    First bounce for this person/company/name: returns the next best
    candidate (excluding tried addresses) at low confidence unless it
    independently verifies. Second bounce: returns None, stop. The
    domain pattern row is marked wrong so future resolves rank it down
    only if no known pair supports it; a bounce on one person can also
    mean that person left, so known-pair inference is not erased.
    """
    ensure_tables(conn)
    conn.execute(
        "INSERT INTO bounce_attempts"
        " (person_profile, company, name, email, pattern, bounced_at)"
        " VALUES (?,?,?,?,?,?)",
        (person_profile, company, name, email, pattern, now_iso()))
    conn.execute(
        "UPDATE domain_patterns SET status='wrong', updated_at=?"
        " WHERE domain=? AND pattern=? AND status='inferred'",
        (now_iso(), domain.lower(), pattern))
    conn.commit()
    attempts = conn.execute(
        "SELECT COUNT(*) c FROM bounce_attempts"
        " WHERE person_profile=? AND company=? AND name=?",
        (person_profile, company, name)).fetchone()["c"]
    if attempts >= 2:
        return {"fallback": None,
                "reason": "second bounce; stop, do not keep guessing"}
    tried = {r["email"] for r in conn.execute(
        "SELECT email FROM bounce_attempts WHERE person_profile=? AND company=?",
        (person_profile, company))}
    pairs = known_pairs_for(conn, domain)
    for cand in generate_candidates(name, domain, known_pairs=pairs, limit=12):
        if cand["email"] not in tried:
            return {"fallback": cand,
                    "reason": "one fallback allowed after first bounce"}
    return {"fallback": None, "reason": "no untried candidates"}


# ---------------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description="Email pattern inference + verification")
    ap.add_argument("--db", default=o.DEFAULT_DB)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("candidates", help="ranked candidates for a name at a domain")
    p.add_argument("name"); p.add_argument("domain")
    p.add_argument("--known", action="append", default=[],
                   help="'Name=email' known pair at the domain, repeatable")

    p = sub.add_parser("infer", help="infer pattern from known pairs")
    p.add_argument("domain")
    p.add_argument("--known", action="append", required=True,
                   help="'Name=email', repeatable")

    p = sub.add_parser("verify", help="syntax + MX + SMTP RCPT probe (no mail sent)")
    p.add_argument("email")
    p.add_argument("--no-smtp", action="store_true")

    p = sub.add_parser("mx", help="MX lookup for a domain")
    p.add_argument("domain")

    p = sub.add_parser("known", help="record a publicly known employee email")
    p.add_argument("name"); p.add_argument("email"); p.add_argument("source")

    p = sub.add_parser("resolve", help="best candidate, verified, stored as contact")
    p.add_argument("person_profile"); p.add_argument("company")
    p.add_argument("name"); p.add_argument("domain")
    p.add_argument("--role", default="recruiter")
    p.add_argument("--no-smtp", action="store_true")

    args = ap.parse_args(argv)

    def parse_known(items):
        pairs = []
        for item in items:
            nm, _, em = item.partition("=")
            pairs.append((nm.strip(), em.strip()))
        return pairs

    if args.cmd == "candidates":
        print(json.dumps(generate_candidates(
            args.name, args.domain, known_pairs=parse_known(args.known)), indent=2))
    elif args.cmd == "infer":
        print(json.dumps(infer_patterns(parse_known(args.known), args.domain),
                         indent=2))
    elif args.cmd == "verify":
        print(json.dumps(verify_email(args.email, do_smtp=not args.no_smtp),
                         indent=2))
    elif args.cmd == "mx":
        hosts, method = mx_lookup(args.domain)
        print(json.dumps({"domain": args.domain, "mx": hosts, "method": method},
                         indent=2))
    elif args.cmd == "known":
        conn = o.connect(args.db)
        print(json.dumps(record_known_email(conn, args.name, args.email,
                                            args.source), indent=2))
    elif args.cmd == "resolve":
        conn = o.connect(args.db)
        print(json.dumps(resolve_contact(
            conn, args.person_profile, args.company, args.name, args.role,
            args.domain, do_smtp=not args.no_smtp), indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
