# jobs-auto

A daily auto-apply pipeline for any job seeker. It scans public company job
boards every morning, scores new postings against your profile, tailors your
resume to each job for ATS keyword matching, queues or submits applications
up to your daily cap, drafts recruiter outreach, and tracks replies so an
interview invite never sits unread.

Everything runs on your machine. Your profile, resumes, and tracker database
never leave it except inside applications you approved sending.

## Quickstart, 5 commands

```
git clone <this repo> jobs-auto && cd jobs-auto
bash install.sh
./venv/bin/python onboard.py
./venv/bin/python engine.py scan --dry-run
./venv/bin/python engine.py status
```

Onboarding asks plain questions and writes `profiles/<yourname>.json`.
The dry run shows today's matches without applying to anything. When the
matches look right, run `engine.py scan` for real, or set up the daily job
below and let it run itself.

Agents can onboard you non-interactively:
`./venv/bin/python onboard.py --answers answers.json`

## Daily automation

With Muse: ask your Muse to set a daily morning cron that runs the scan,
tailors resumes for queued matches, submits only if your consent is recorded,
drafts outreach, checks your mailbox for replies, and reports anything real.
The bundled `SKILL.md` teaches Muse exactly this.

Without Muse, plain cron works for the scan step:

```
15 8 * * 1-5 cd ~/jobs-auto && ./venv/bin/python engine.py scan >> scan.log 2>&1
```

## Consent gates, non-negotiable

- Nothing is submitted under your name unless `auto_submit` is true in your
  profile and a consent date is recorded. Onboarding explains this in plain
  words before asking.
- No recruiter email is sent without the same recorded yes, from your own
  mailbox.
- Resume tailoring is truthful only. It reorders and rewords your real
  experience to match a job description. It never invents skills, employers,
  or dates. Missing keywords you cannot claim are reported, not faked.
- Daily cap is hard. Default 10, maximum 50.

## Honest limits

- Public boards only. It reads Greenhouse (and similar) public listing APIs.
  Jobs behind logins, LinkedIn Easy Apply, and company portals with accounts
  are out of scope for the scanner.
- Sponsorship is not in public listing data. If you need sponsorship, each
  posting needs a human or agent check before applying. The profile records
  your need so the pipeline can flag it, it cannot magically know.
- Recruiter emails are hard to find legitimately. The outreach module uses
  public sources only and marks guessed patterns low-confidence, never
  auto-sent. Expect drafts you approve, not magic inbox access.
- Final submission on many boards needs a browser form step. The engine
  prepares a ready-to-submit queue with every field prefilled; a browser
  agent or you complete the click. Fully headless submission is not promised.
- Volume is not magic. 10 tailored applications a day to real matches beats
  500 sprayed ones, and this tool is built for the first kind.

## Workday: an account per company, handled

Workday demands a new Candidate Home account for every employer. The account
factory in `submitter/workday.py` makes that routine: it resolves any
company tenant from a name or a pasted job URL, pulls listings from the
public CXS JSON endpoint (verified live Dec 23, 2026: NVIDIA, Adobe 282
postings, Intel 821, PayPal 492), and keeps one vault record per person per
tenant outside this repo at mode 600, with a generated 24+ character unique
password, a plus-address email alias so verification mail lands in one
mailbox, an account state machine, and session reuse. A browser agent runs
the exact creation plan the module emits, solves captcha in session, pulls
the verification code or link from your Gmail, then works the apply wizard
with every resume-parsed field verified against your profile before submit.
SMS MFA tenants and SSO-only tenants stop as needs_human, plainly. No
account is ever created without your recorded consent.

## Profile schema

One JSON per person in `profiles/`. See `profiles/EXAMPLE.json`.
Keys: name, email, phone, location, work_auth, sponsorship_needed,
target_roles, locations, seniority, skills, skip_words, resume_path,
daily_apply_cap, min_score, auto_submit, consent_recorded_date.

## Privacy

Local-first. `tracker.db`, profiles, and tailored resumes stay in this
folder on your machine. No analytics, no phone-home, no account with us.
The only network calls are to public job board APIs and, when you approve,
the application and email sends themselves.

## License

MIT. Use it, fork it, sell services on top of it. Open source af.

## Daily automation

One command runs the whole loop: scan, tailor, submitter dry-run
validation, outreach drafts, reply alert count, and a saved summary.
It never submits and never sends. Real submission is a browser step
that runs only with recorded consent.

    ./venv/bin/python run_daily.py
    ./venv/bin/python run_daily.py --dry-run
    ./venv/bin/python run_daily.py --profile NAME --limit 5

With Muse, set two weekday crons in the user's local timezone:

1. Weekdays at 7:00 AM local: run `./venv/bin/python run_daily.py`
   in the jobs-auto folder. Then submit the ready queue in the
   browser only if the profile has auto_submit true and a consent
   date recorded, up to the daily cap, and record each result in
   tracker.db. Report the summary numbers: queued, tailored,
   validation status, drafts created, pending alerts. Name every
   packet that validation marked incomplete and why.
2. Weekdays in the evening, about 6:00 PM local: check the user's
   mailbox for replies from companies in tracker.db, classify each
   as interview, assessment, rejection, or other, record alerts,
   and tell the user the same evening about interviews and
   assessments. Rejections get one line. Never invent a reply.

Without Muse, plain crontab does the scan, tailor, validation, and
drafts. The evening line only reports pending alerts. Mailbox reply
checking and browser submission need an agent or a human.

    0 7 * * 1-5 cd ~/jobs-auto && ./venv/bin/python run_daily.py >> summaries/cron.log 2>&1
    0 18 * * 1-5 cd ~/jobs-auto && ./venv/bin/python outreach/outreach.py alerts >> summaries/alerts.log 2>&1

## Universal: any person, any country, any posting, any board

ANY is the design rule. A citizen applying at home gets zero
immigration questions. An immigrant gets targeting by visa type and
target country. Anyone can paste any job link and get a packet.

- Profile schema v2 (`profiles/profile_schema.py`): country of
  residence, target countries, citizenships, per-country work
  authorization with free-form visa status (US stem_opt/h1b_transfer,
  GB skilled_worker, CA pgwp, DE blue_card, IN citizen, ...),
  languages, salary currency, remote and timezone constraints.
  v1 profiles migrate in memory, backward compatible.
- Country packs (`data/countries/<code>.json`): US, IN, GB, CA, DE,
  AU, AE, SG shipped. Each pack: major job boards, ATS presence,
  work visa routes, sponsorship signal phrases, salary norms source,
  resume conventions (photo, length, date format). New country =
  one new JSON file, no code change. US pack points at
  `data/h1b_sponsors.json` and `data/opt_friendly.json`.
- Any posting intake: `python3 intake.py <url>` identifies the ATS
  (greenhouse, lever, ashby, workday, smartrecruiters, workable,
  jobvite, icims, taleo, bamboohr, recruitee, personio, teamtailor,
  linkedin, indeed, or custom), fetches the JD, tailors the resume,
  queues a packet, records the tracker row, drafts outreach.
  `--dry-run` shows the packet without writing.
- Generic adapter (`submitter/generic.py`) plus one contract for all
  boards (`submitter/base.py`): fetch_listings, fetch_form,
  map_fields, submit_guarded. Recruitee and Personio public listing
  APIs added (`submitter/extra_boards.py`). BambooHR and Teamtailor
  have no clean public JSON listings; generic extraction plus the
  browser step covers them.

### ANY matrix: what works today vs roadmap

| Person | Countries | Boards | Today | Roadmap |
|---|---|---|---|---|
| Citizen at home | US IN GB CA DE AU AE SG packs | Greenhouse Lever Ashby Workable SmartRecruiters Recruitee Personio | Scan, tailor, queue, browser submit, outreach, reply alerts | More boards per pack |
| Citizen at home | Any other country | Any posting URL | intake.py packet, tailor, outreach draft | Country pack on demand |
| Immigrant, US | US | Sponsor-tagged boards | STEM OPT, new H-1B, transfer targeting with sponsor data | E-Verify bulk list |
| Immigrant, other | GB CA DE AU AE SG | Pack boards plus any URL | Visa route summary, signal phrases, intake, tailor | Sponsor licence datasets per country |
| Anyone | Any | LinkedIn, Indeed, company site link | intake.py identifies ATS, JD, packet | Easy-apply native submit |
| Anyone | Any | Workday, iCIMS, Taleo | Detected, packet, browser account step with OTP from email | Session reuse hardening |

Honest limits: most hosted forms are JS-rendered behind captcha, so
generic extraction often returns needs_browser with the JD and ATS
identified, and the browser step finishes the form. That is the
designed last click, not a failure. Salary and visa thresholds in
packs are dated and marked approximate; check the official source
before quoting a number to an employer or an officer.
