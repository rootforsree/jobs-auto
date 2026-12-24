# tailor - ATS resume tailoring for jobs-auto

Takes one person's base resume and one job description. Writes a tailored
resume (PDF + plain text) and a keyword coverage report. Truthful only:
it surfaces real experience first and mirrors JD wording only where the
resume or the profile's verified skills support it. Keywords the person
cannot claim are listed in the report and never written into the resume.

## Setup

A venv already exists at `venv/` with reportlab and pdfplumber.
Recreate anywhere with:

```
python3 -m venv venv
./venv/bin/pip install reportlab pdfplumber
```

## Usage

```
./venv/bin/python tailor.py \
  --resume /path/to/resume.pdf \
  --jd-file /path/to/jd.txt \
  --person "Jane Doe" --company Reddit --job-id 8147559 \
  --out out/
```

Or straight from a Greenhouse posting URL (company and job id are read
from the URL):

```
./venv/bin/python tailor.py --resume resume.pdf \
  --jd-url https://job-boards.greenhouse.io/reddit/jobs/8147559 \
  --out out/
```

Resume input can be PDF, plain text, or a JSON profile:
`{name, contact, summary, skills_lines[], verified_skills[], sections[]}`
where sections are `{heading, entries: [{title, bullets[]}]}`.
`verified_skills` is how a friend declares true skills that are not yet
written in the base resume; only those may be added by tailoring.

## Output, per run

- `person_company_jobid.pdf` - ATS-safe: single column, standard headings
  (Summary, Core Skills, then the resume's own sections), no tables or
  graphics.
- `person_company_jobid.txt` - same content as plain text for form fields.
- `person_company_jobid.coverage.json` and `.coverage.md` - JD keywords,
  matched, missing-but-true (added), missing-and-not-claimed (left out),
  coverage percent before and after. Stdout prints the same JSON.

## How tailoring works

1. Extract JD keywords from a built-in skill lexicon with aliases
   (about 90 canonical terms: languages, frontend, backend, cloud,
   practice). Extend `LEXICON` in tailor.py as new roles appear.
2. Score the base resume: exact JD wording present counts as matched;
   a real skill under different wording (resume says "responsive UIs",
   JD says "Responsive Design") counts as missing-but-true and the JD
   term is added to Core Skills; anything else is not claimed.
3. Rewrite the summary lead with the top matched real skills, reorder
   skills lines and bullets inside each job so matching experience
   comes first. No bullet text is invented or edited.

## How the pipeline calls it

For each friend profile and each new matching job, the pipeline runs
tailor.py once with that friend's resume, the JD text or URL, and an
output folder per application, then reads the coverage JSON from stdout.
Suggested gate: submit only when coverage_after_pct clears a floor the
pipeline sets (for example 40%), and log missing_and_not_claimed so a
human can see why a job was skipped or a resume needs real updates.

## Test run, Dec 23 2026

the owner's resume against Reddit "Front End Software Engineer, Consumer
Engineering" (Greenhouse job 8147559, fetched live). 21 JD keywords.
Coverage 47.6% before, 61.9% after. Added as true: Responsive Design,
Cross-functional Collaboration, Analytics. Left unclaimed: A/B Testing,
Authentication, GraphQL, Growth, SEO, Technical Leadership, Testing,
UI/UX. Outputs in `test-out/`. Nothing was submitted.

## Limits

- Keyword extraction is lexicon based, not an LLM. New tools or niche
  terms outside the lexicon are missed until added.
- PDF text extraction can glue words in some resumes (the owner's has a
  few, for example "Designanddevelop..."). Matching handles glued text,
  but the tailored PDF carries those glued words through. A JSON profile
  per friend gives clean output and is the recommended pipeline input.
- Tailored output can run 3 pages when the base resume is 2 pages,
  because the summary lead and matched-skills line are added on top.
- It reorders and surfaces; it does not rewrite bullets. Bullet quality
  still comes from the base resume.
