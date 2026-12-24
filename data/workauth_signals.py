#!/usr/bin/env python3
"""Classify work-authorization signals in a job description.

Input: JD text (plain or HTML). Output dict:
  sponsor_signal: yes | no | unknown   (will employer sponsor visas)
  opt_signal: yes | no | unknown       (OPT / STEM OPT / E-Verify friendly)
  clearance_required: bool             (US citizen / clearance gate)
  evidence: list of matched phrases, each {kind, phrase}
  score_adjustment: int, ranking delta for OPT/sponsorship profiles

Rules are phrase based and conservative. Silence is unknown, never no.
A hard no phrase beats a soft yes phrase. Clearance gates are a hard no
for F-1 OPT profiles.
"""
import html
import re

YES_SPONSOR = [
    r"visa sponsorship (?:is )?available",
    r"(?:we|will|can|do) sponsor",
    r"sponsorship (?:is )?provided",
    r"h-?1b sponsorship",
    r"sponsor (?:work )?visas?",
    r"immigration sponsorship",
    r"work authorization (?:support|assistance|sponsorship)",
    r"relocation and visa",
]
YES_OPT = [
    r"\bopt\b", r"stem opt", r"e-?verify", r"f-?1 (?:students|visa|opt)",
    r"curricular practical training", r"\bcpt\b",
    r"international (?:students|graduates|candidates) (?:welcome|encouraged)",
    r"new graduates? (?:on|with) (?:opt|f-?1)",
]
NO_SPONSOR = [
    r"(?:will|do|does|can) not sponsor",
    r"no (?:visa )?sponsorship",
    r"sponsorship (?:is )?not (?:available|provided|offered)",
    r"unable to sponsor",
    r"without (?:the need for )?(?:current or future )?sponsorship",
    r"authorized to work in the (?:us|united states) without sponsorship",
    r"must be authorized to work[^.]{0,80}without[^.]{0,40}sponsor",
    r"no (?:current or future )?sponsorship (?:will be|is)",
    r"not (?:able|willing) to (?:provide|offer) (?:visa )?sponsorship",
]
TRANSFER_YES = [
    r"h-?1b transfer", r"visa transfer", r"transfer (?:your )?(?:h-?1b|visa|sponsorship)",
    r"existing (?:h-?1b|work) (?:visa|authorization) holders?",
    r"currently (?:on|hold(?:ing)?) (?:an )?h-?1b",
    r"change of employer", r"h-?1b portability",
]
NEW_SPONSOR_YES = [
    r"new h-?1b", r"first[- ]time (?:h-?1b|sponsorship)",
    r"sponsor (?:new|initial) (?:h-?1b|visas?)",
    r"cap registration", r"h-?1b lottery", r"register (?:you )?for the h-?1b",
    r"sponsorship for (?:new graduates|opt|f-?1|international)",
]
CLEARANCE = [
    r"security clearance", r"top secret", r"\bts/sci\b", r"secret clearance",
    r"us citizens? only", r"u\.s\. citizens? only",
    r"must be a (?:us|u\.s\.) citizen",
    r"citizenship (?:is )?required", r"green card (?:holders? )?only",
    r"permanent residents? only", r"\bitar\b[^.]{0,60}citizen",
    r"eligible for (?:a )?(?:security )?clearance",
    r"active (?:security )?clearance",
]


def _clean(text):
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).lower()


def _find(patterns, text, kind, evidence):
    hit = False
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            hit = True
            evidence.append({"kind": kind, "phrase": m.group(0)[:120]})
    return hit


def classify(jd_text):
    text = _clean(jd_text)
    evidence = []
    clearance = _find(CLEARANCE, text, "clearance", evidence)
    no = _find(NO_SPONSOR, text, "sponsor_no", evidence)
    yes = _find(YES_SPONSOR, text, "sponsor_yes", evidence)
    opt_yes = _find(YES_OPT, text, "opt_yes", evidence)
    transfer_yes = _find(TRANSFER_YES, text, "transfer_yes", evidence)
    new_yes = _find(NEW_SPONSOR_YES, text, "new_sponsor_yes", evidence)
    if clearance or no:
        sponsor = "no"
    elif yes or transfer_yes or new_yes:
        sponsor = "yes"
    else:
        sponsor = "unknown"
    if clearance or no:
        opt = "no"
    elif opt_yes or yes:
        opt = "yes"
    else:
        opt = "unknown"
    adj = {"yes": 2, "unknown": 0, "no": -4}[sponsor]
    if opt == "yes":
        adj += 1
    if clearance:
        adj -= 4
    return {
        "sponsor_signal": sponsor,
        "opt_signal": opt,
        "clearance_required": bool(clearance),
        "transfer_signal": "no" if (clearance or no) else ("yes" if (transfer_yes or yes) else "unknown"),
        "new_sponsorship_signal": "no" if (clearance or no) else ("yes" if (new_yes or yes) else "unknown"),
        "evidence": evidence,
        "score_adjustment": adj,
    }


def is_opt_profile(profile):
    wa = (profile.get("work_auth") or "").lower()
    return bool(profile.get("sponsorship_needed")) or any(
        w in wa for w in ("opt", "f-1", "f1", "stem", "sponsor"))


if __name__ == "__main__":
    import json
    import sys
    print(json.dumps(classify(sys.stdin.read()), indent=2))
