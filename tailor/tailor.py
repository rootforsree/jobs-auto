#!/usr/bin/env python3
"""tailor.py - truthful ATS resume tailoring for the jobs-auto pipeline.

Input : base resume (PDF, plain text, or JSON profile) + job description
        (text file or URL; Greenhouse board URLs use the public API).
Output: tailored resume PDF + plain text named person_company_jobid.*,
        plus a keyword coverage report (JSON + Markdown).

Truth rule: it only surfaces experience already in the resume or in the
profile's verified_skills list. JD keywords the person cannot claim are
listed as missing-and-not-claimed and never written into the resume.

Usage:
  python3 tailor.py --resume resume.pdf --jd-file jd.txt \
      --person "Jane Doe" --company Reddit --job-id 8147559 \
      --out out/
  python3 tailor.py --resume profile.json --jd-url <greenhouse url> --out out/
"""
import argparse, html, json, re, sys, urllib.request
from pathlib import Path

# ---------------------------------------------------------------- lexicon
# canonical term -> aliases (all matched case-insensitively, word bounded)
LEXICON = {
    # languages
    "JavaScript": ["javascript", "js"], "TypeScript": ["typescript", "ts"],
    "Python": ["python"], "Java": ["java"], "Go": ["golang", "go"],
    "Rust": ["rust"], "C++": ["c++"], "C#": ["c#"], "PHP": ["php"],
    "Ruby": ["ruby"], "Swift": ["swift"], "Kotlin": ["kotlin"],
    "SQL": ["sql"], "HTML5": ["html5", "html"], "CSS3": ["css3", "css"],
    # frontend
    "React": ["react", "react.js", "reactjs"], "Next.js": ["next.js", "nextjs"],
    "Angular": ["angular"], "Vue": ["vue", "vue.js"], "Svelte": ["svelte"],
    "Redux": ["redux"], "Tailwind CSS": ["tailwind css", "tailwind"],
    "Webpack": ["webpack"], "Vite": ["vite"], "GraphQL": ["graphql"],
    "REST APIs": ["rest apis", "restful apis", "rest api", "restful"],
    "WebSockets": ["websockets", "websocket"], "Flutter": ["flutter"],
    "React Native": ["react native"], "D3.js": ["d3.js", "d3"],
    "Accessibility": ["accessibility", "a11y", "wcag"],
    "Responsive Design": ["responsive design", "responsive ui", "responsive"],
    "Performance Optimization": ["performance optimization", "web performance",
                                 "performance tuning", "load time"],
    "SEO": ["seo"], "A/B Testing": ["a/b testing", "ab testing", "experimentation"],
    "Design Systems": ["design system", "design systems"],
    "UI/UX": ["ui/ux", "user experience", "user interface"],
    # backend / infra
    "Node.js": ["node.js", "nodejs", "node"], "Spring Boot": ["spring boot", "spring"],
    "Django": ["django"], "Flask": ["flask"], "FastAPI": ["fastapi"],
    "Microservices": ["microservices", "microservice"],
    "Distributed Systems": ["distributed systems", "distributed system",
                            "large-scale distributed"],
    "System Design": ["system design"], "API Design": ["api design"],
    "AWS": ["aws", "amazon web services"], "Lambda": ["lambda"],
    "S3": ["s3"], "SQS": ["sqs"], "API Gateway": ["api gateway"],
    "CloudFormation": ["cloudformation"], "CDK": ["cdk"],
    "ElastiCache": ["elasticache"], "Cognito": ["cognito"], "EC2": ["ec2"],
    "Bedrock": ["bedrock"], "GCP": ["gcp", "google cloud"],
    "Azure": ["azure"], "Docker": ["docker"], "Kubernetes": ["kubernetes", "k8s"],
    "CI/CD": ["ci/cd", "continuous integration", "continuous delivery",
              "continuous deployment"],
    "GitHub Actions": ["github actions"], "Terraform": ["terraform"],
    "Infrastructure as Code": ["infrastructure as code", "iac"],
    "Monitoring": ["monitoring", "observability", "cloudwatch"],
    "PostgreSQL": ["postgresql", "postgres"], "MySQL": ["mysql"],
    "MongoDB": ["mongodb"], "Redis": ["redis"], "Kafka": ["kafka"],
    "Serverless": ["serverless"], "Linux": ["linux"], "Git": ["git"],
    # practice / concepts
    "Agile": ["agile", "scrum", "sprints"], "Code Review": ["code review", "code reviews"],
    "Testing": ["unit testing", "unit tests", "integration testing", "jest",
                "cypress", "playwright", "test automation"],
    "Data Structures": ["data structures"], "Algorithms": ["algorithms"],
    "OOP": ["oop", "object-oriented", "object oriented"],
    "Machine Learning": ["machine learning", "ml models"],
    "Security": ["security", "iam", "encryption"],
    "Cross-functional Collaboration": ["cross-functionally", "cross-functional",
                                       "cross functional"],
    "Oncall": ["oncall", "on-call"], "Scalability": ["scalable", "scalability", "scale"],
    "Real-time Systems": ["real-time", "real time"],
    "CLI Tooling": ["cli tooling", "cli tools", "command line"],
    "Technical Leadership": ["technical leadership", "mentoring", "mentor"],
    "Product Thinking": ["product thinking", "product sense"],
    "Analytics": ["analytics", "data-driven", "metrics"],
    "Experimentation Platforms": ["experimentation platform"],
    "Growth": ["growth engineering", "conversion funnel", "user acquisition"],
    "Notifications": ["notifications"], "Authentication": ["authentication", "auth"],
    "Caching": ["caching", "cache"], "CDN": ["cdn"],
    "Web Vitals": ["web vitals", "core web vitals", "lighthouse"],
}

def term_in(text, aliases):
    low = " " + text.lower() + " "
    for a in aliases:
        if re.search(r"(?<![a-z0-9+#.])" + re.escape(a) + r"(?![a-z0-9+#])", low):
            return a
    return None

def extract_jd_keywords(jd_text):
    """Return {canonical: alias_found} for lexicon terms present in the JD."""
    found = {}
    for canon, aliases in LEXICON.items():
        hit = term_in(jd_text, aliases)
        if hit:
            found[canon] = hit
    return found

# ---------------------------------------------------------------- resume in
def read_resume(path):
    p = Path(path)
    if p.suffix.lower() == ".json":
        return parse_json_profile(json.loads(p.read_text()))
    if p.suffix.lower() == ".pdf":
        import pdfplumber
        with pdfplumber.open(p) as pdf:
            text = "\n".join((pg.extract_text() or "") for pg in pdf.pages)
    else:
        text = p.read_text(errors="ignore")
    return parse_text_resume(text)

def parse_json_profile(d):
    return {
        "name": d.get("name", "Candidate"),
        "contact": d.get("contact", ""),
        "summary": d.get("summary", ""),
        "skills_lines": d.get("skills_lines", []),
        "verified_skills": d.get("verified_skills", []),
        "sections": d.get("sections", []),  # [{heading, entries:[{title, bullets}]}]
        "raw": json.dumps(d),
    }

HEADINGS = ["Professional Summary", "Summary", "Core Skills", "Skills",
            "Technical Skills", "Professional Experience", "Experience",
            "Work Experience", "Education", "Projects", "Certifications"]

def clean(line):
    line = line.replace("\u2022", "•").strip()
    line = re.sub(r"(\w)-\s*$", r"\1", line)  # de-hyphenate line wraps
    return line

def parse_text_resume(text):
    text = re.sub(r"-\n", "", text)  # join hyphenated wraps
    lines = [clean(l) for l in text.splitlines()]
    lines = [l for l in lines if l and not re.fullmatch(r"\d+", l)]
    name = lines[0] if lines else "Candidate"
    contact = " | ".join(lines[1:3]) if len(lines) > 2 else ""
    sections, cur, entry = [], None, None
    summary, skills_lines = "", []
    mode = "header"
    for line in lines[1:]:
        if line in HEADINGS:
            mode = line
            if line not in ("Professional Summary", "Summary", "Core Skills",
                            "Skills", "Technical Skills"):
                cur = {"heading": line, "entries": []}
                sections.append(cur)
                entry = None
            continue
        if mode in ("Professional Summary", "Summary"):
            summary = (summary + " " + line).strip()
        elif mode in ("Core Skills", "Skills", "Technical Skills"):
            item = line.lstrip("• ").strip()
            if skills_lines and ":" not in item:
                skills_lines[-1] += " " + item  # wrapped skills line
            else:
                skills_lines.append(item)
        elif cur is not None:
            if line.startswith("•"):
                if entry is None:
                    entry = {"title": "", "bullets": []}
                    cur["entries"].append(entry)
                entry["bullets"].append(line.lstrip("• ").strip())
            elif entry is not None and entry["bullets"] and \
                    not re.search(r"(19|20)\d\d", line) and len(line) < 90 and \
                    not line[0].isupper():
                entry["bullets"][-1] += " " + line  # wrapped bullet line
            else:
                entry = {"title": line, "bullets": []}
                cur["entries"].append(entry)
    return {"name": name, "contact": contact, "summary": summary,
            "skills_lines": skills_lines, "verified_skills": [],
            "sections": sections, "raw": text + " " + re.sub(r"[^a-z0-9]", "", text.lower())}

# ---------------------------------------------------------------- JD in
def read_jd(jd_file=None, jd_url=None):
    if jd_file:
        return Path(jd_file).read_text(errors="ignore"), {}
    m = re.search(r"greenhouse\.io/([^/]+)/jobs/(\d+)", jd_url or "")
    if m:
        api = f"https://boards-api.greenhouse.io/v1/boards/{m.group(1)}/jobs/{m.group(2)}"
        req = urllib.request.Request(api, headers={"User-Agent": "jobs-auto/0.1"})
        d = json.load(urllib.request.urlopen(req, timeout=30))
        text = html.unescape(d.get("content", ""))
        text = re.sub(r"<[^>]+>", "\n", text)
        text = re.sub(r"\n{2,}", "\n", text).strip()
        meta = {"company": m.group(1), "job_id": m.group(2),
                "title": d.get("title", "")}
        return f"{d.get('title','')}\n\n{text}", meta
    req = urllib.request.Request(jd_url, headers={"User-Agent": "jobs-auto/0.1"})
    raw = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", "\n", text))
    return re.sub(r"\n{2,}", "\n", text).strip(), {}

# ---------------------------------------------------------------- tailoring
def coverage(resume, jd_keywords):
    matched, missing_true, missing_not = [], [], []
    verified = [v.lower() for v in resume.get("verified_skills", [])]
    for canon, jd_alias in jd_keywords.items():
        aliases = LEXICON[canon]
        squashed = re.sub(r"[^a-z0-9]", "", resume["raw"].lower())
        if term_in(resume["raw"], aliases) or any(
                re.sub(r"[^a-z0-9]", "", a) in squashed for a in aliases
                if len(re.sub(r"[^a-z0-9]", "", a)) >= 6):
            # JD uses a different surface form than the resume: mirror it
            in_resume_alias = term_in(resume["raw"], [jd_alias])
            if in_resume_alias:
                matched.append(canon)
            else:
                missing_true.append((canon, jd_alias))
        elif canon.lower() in verified or any(a in verified for a in aliases):
            missing_true.append((canon, jd_alias))
        else:
            missing_not.append(canon)
    return matched, missing_true, missing_not

def bullet_score(bullet, jd_keywords):
    return sum(1 for canon in jd_keywords
               if term_in(bullet, LEXICON[canon]))

def tailor(resume, jd_text, jd_title=""):
    jd_kw = extract_jd_keywords(jd_text)
    matched, missing_true, missing_not = coverage(resume, jd_kw)
    surfaced = matched + [c for c, _ in missing_true]

    # summary: lead with matched real skills, keep original summary after
    top = surfaced[:8]
    role = jd_title.split(",")[0].strip() if jd_title else ""
    lead = ""
    if top:
        lead = (f"Experience with {', '.join(top[:-1])} and {top[-1]}."
                if len(top) > 1 else f"Experience with {top[0]}.")
        if role:
            lead = f"{role} candidate. " + lead
    summary = (lead + " " + resume["summary"]).strip()

    # skills: matched terms first line, then original lines reordered by hits
    skills = []
    if surfaced:
        skills.append(", ".join(surfaced))
    ranked = sorted(resume["skills_lines"],
                    key=lambda s: -bullet_score(s, jd_kw))
    skills.extend(ranked)

    # bullets: matching real experience first, stable within equal scores
    sections = []
    for sec in resume["sections"]:
        entries = []
        for e in sec["entries"]:
            bullets = sorted(e["bullets"],
                             key=lambda b: -bullet_score(b, jd_kw))
            entries.append({"title": e["title"], "bullets": bullets})
        sections.append({"heading": sec["heading"], "entries": entries})

    tailored_text_for_score = summary + " " + " ".join(skills)
    report = {
        "jd_keywords": sorted(jd_kw.keys()),
        "matched": sorted(matched),
        "missing_but_true_added": [c for c, _ in missing_true],
        "missing_and_not_claimed": sorted(missing_not),
        "coverage_before_pct": round(100 * len(matched) / max(len(jd_kw), 1), 1),
        "coverage_after_pct": round(
            100 * len([c for c in surfaced
                       if term_in(tailored_text_for_score + " " + resume["raw"],
                                  LEXICON[c])]) / max(len(jd_kw), 1), 1),
    }
    doc = {"name": resume["name"], "contact": resume["contact"],
           "summary": summary, "skills": skills, "sections": sections}
    return doc, report

# ---------------------------------------------------------------- output
def to_plain_text(doc):
    out = [doc["name"], doc["contact"], "", "Summary", doc["summary"], "",
           "Core Skills"]
    out += [f"- {s}" for s in doc["skills"]]
    for sec in doc["sections"]:
        out += ["", sec["heading"]]
        for e in sec["entries"]:
            if e["title"]:
                out.append(e["title"])
            out += [f"- {b}" for b in e["bullets"]]
    return "\n".join(out) + "\n"

def to_pdf(doc, path):
    from reportlab.lib.pagesizes import LETTER
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer,
                                    ListFlowable, ListItem)
    from xml.sax.saxutils import escape
    name_s = ParagraphStyle("name", fontName="Helvetica-Bold", fontSize=16,
                            leading=19)
    contact_s = ParagraphStyle("contact", fontName="Helvetica", fontSize=9.5,
                               leading=12)
    head_s = ParagraphStyle("head", fontName="Helvetica-Bold", fontSize=12,
                           leading=15, spaceBefore=9, spaceAfter=4)
    title_s = ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=10.5,
                             leading=13, spaceBefore=8, spaceAfter=2)
    body_s = ParagraphStyle("body", fontName="Helvetica", fontSize=9.5,
                            leading=12.5)
    story = [Paragraph(escape(doc["name"]), name_s)]
    if doc["contact"]:
        story.append(Paragraph(escape(doc["contact"]), contact_s))
    story += [Paragraph("Summary", head_s),
              Paragraph(escape(doc["summary"]), body_s),
              Paragraph("Core Skills", head_s)]
    story.append(ListFlowable(
        [ListItem(Paragraph(escape(s), body_s)) for s in doc["skills"]],
        bulletType="bullet", leftIndent=14))
    for sec in doc["sections"]:
        story.append(Paragraph(escape(sec["heading"]), head_s))
        for e in sec["entries"]:
            if e["title"]:
                story.append(Paragraph(escape(e["title"]), title_s))
            if e["bullets"]:
                story.append(ListFlowable(
                    [ListItem(Paragraph(escape(b), body_s))
                     for b in e["bullets"]],
                    bulletType="bullet", leftIndent=14))
    SimpleDocTemplate(str(path), pagesize=LETTER,
                      leftMargin=0.75 * inch, rightMargin=0.75 * inch,
                      topMargin=0.6 * inch, bottomMargin=0.6 * inch,
                      title=f"{doc['name']} resume").build(story)

def slug(s):
    return re.sub(r"[^a-z0-9]+", "_", (s or "").lower()).strip("_") or "x"

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--resume", required=True)
    ap.add_argument("--jd-file")
    ap.add_argument("--jd-url")
    ap.add_argument("--person")
    ap.add_argument("--company", default="company")
    ap.add_argument("--job-id", default="job")
    ap.add_argument("--jd-title", default="")
    ap.add_argument("--out", default="out")
    a = ap.parse_args()
    if not (a.jd_file or a.jd_url):
        ap.error("give --jd-file or --jd-url")
    resume = read_resume(a.resume)
    jd_text, meta = read_jd(a.jd_file, a.jd_url)
    company = a.company if a.company != "company" else meta.get("company", "company")
    job_id = a.job_id if a.job_id != "job" else meta.get("job_id", "job")
    title = a.jd_title or meta.get("title", "") or jd_text.splitlines()[0]
    doc, report = tailor(resume, jd_text, title)
    person = a.person or resume["name"]
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    base = f"{slug(person)}_{slug(company)}_{slug(str(job_id))}"
    (out / f"{base}.txt").write_text(to_plain_text(doc))
    to_pdf(doc, out / f"{base}.pdf")
    report.update({"person": person, "company": company, "job_id": str(job_id),
                   "jd_title": title,
                   "files": [f"{base}.pdf", f"{base}.txt"]})
    (out / f"{base}.coverage.json").write_text(json.dumps(report, indent=2))
    md = [f"# Coverage: {person} -> {company} {job_id}", "",
          f"JD keywords found: {len(report['jd_keywords'])}",
          f"Coverage before: {report['coverage_before_pct']}%",
          f"Coverage after: {report['coverage_after_pct']}%", "",
          "## Matched (already in resume)",
          ", ".join(report["matched"]) or "none", "",
          "## Missing but true (added, from profile or JD wording of real skill)",
          ", ".join(report["missing_but_true_added"]) or "none", "",
          "## Missing and not claimed (left out honestly)",
          ", ".join(report["missing_and_not_claimed"]) or "none", ""]
    (out / f"{base}.coverage.md").write_text("\n".join(md))
    print(json.dumps(report, indent=2))
    return 0

if __name__ == "__main__":
    sys.exit(main())
