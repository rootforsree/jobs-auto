#!/usr/bin/env python3
"""Recruitee + Personio adapters: clean public listing endpoints.

Verified live 2026-12-23:
  Recruitee: GET https://{slug}.recruitee.com/api/offers/
             (bunq board: 20 offers, full JD HTML included)
  Personio:  GET https://{slug}.jobs.personio.com/xml
             (personio board: 68 positions; .de host also works)
BambooHR and Teamtailor have no clean public JSON listing endpoint:
BambooHR careers pages are a JS app shell, Teamtailor is HTML/RSS-less
on tenant domains. Both are handled by generic.py form extraction and
the browser submit step. Submission on all four is hosted-form plus
captcha/bot checks, so submit_guarded is dry-run plus browser handoff.
"""
import json, re, urllib.request
import xml.etree.ElementTree as ET

UA = {"User-Agent": "jobs-auto/0.1 (applicant agent, consent recorded)"}


def _get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def _strip_html(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", text).strip()


def fetch_recruitee(slug):
    data = json.loads(_get(f"https://{slug}.recruitee.com/api/offers/"))
    jobs = []
    for o in data.get("offers", []):
        jobs.append({
            "source": "recruitee", "company": slug,
            "job_id": f"recruitee:{slug}:{o.get('id')}",
            "title": o.get("title"),
            "location": o.get("location") or o.get("city"),
            "url": o.get("careers_url"),
            "apply_url": (o.get("careers_url") or "") + "/apply"
            if o.get("careers_url") else None,
            "description_plain": _strip_html(
                (o.get("description") or "") + " "
                + (o.get("requirements") or "")),
            "department": o.get("department"),
            "employment_type": o.get("employment_type_code"),
        })
    return jobs


def fetch_personio(slug, host="com"):
    raw = _get(f"https://{slug}.jobs.personio.{host}/xml")
    root = ET.fromstring(raw)
    jobs = []
    for pos in root.iter("position"):
        def t(tag):
            el = pos.find(tag)
            return el.text.strip() if el is not None and el.text else ""
        descs = []
        for d in pos.iter("jobDescription"):
            name, val = d.find("name"), d.find("value")
            if val is not None and val.text:
                descs.append(_strip_html(val.text))
        pid = t("id")
        jobs.append({
            "source": "personio", "company": slug,
            "job_id": f"personio:{slug}:{pid}",
            "title": t("name"), "location": t("office"),
            "url": f"https://{slug}.jobs.personio.{host}/job/{pid}",
            "apply_url": f"https://{slug}.jobs.personio.{host}/job/{pid}#apply",
            "description_plain": " ".join(descs),
            "department": t("department"),
            "employment_type": t("employmentType"),
        })
    return jobs


def fetch_listings(board):
    """board = 'recruitee:slug' or 'personio:slug'."""
    kind, _, slug = board.partition(":")
    if kind == "recruitee":
        return fetch_recruitee(slug)
    if kind == "personio":
        return fetch_personio(slug)
    raise ValueError(f"extra_boards does not know {board!r}; "
                     "use recruitee:slug or personio:slug")


def fetch_form(job_or_url):
    from generic import fetch_form as generic_fetch
    url = job_or_url["apply_url"] if isinstance(job_or_url, dict) \
        else job_or_url
    return generic_fetch(url)


def map_fields(form, profile, packet=None):
    from generic import map_fields as generic_map
    return generic_map(form, profile, packet)


def submit_guarded(packet, really=False):
    return {"status": "dry_run" if not really else "needs_human",
            "detail": "hosted form plus bot checks; browser step submits "
                      "the prefilled packet (submitter/BROWSER_SUBMIT.md)"}
