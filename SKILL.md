---
name: jobs_auto_apply
description: Run a daily auto-apply job search for the user: onboard them once, scan public job boards every morning, tailor their resume per job, submit applications only with recorded consent, draft recruiter outreach, track replies, and alert on interviews. Use when the user wants help applying to jobs, wants applications sent daily in the background, or asks to set up job hunting automation.
---

# jobs-auto: daily auto-apply for any job seeker

System location: the jobs-auto repo folder (engine.py, onboard.py, tailor/,
outreach/, profiles/, tracker.db). If it is not installed yet, clone it and
run `bash install.sh` (checks Python 3.10+, creates venv).

## Consent gates, check before every send

1. Never submit an application or send a recruiter email unless the user's
   profile has `auto_submit: true` AND a `consent_recorded_date`. If either
   is missing, queue and draft only, then ask.
2. Explain auto-submit in plain words before recording consent: applications
   go out under their name without per-job approval, up to the daily cap,
   and they can turn it off any time.
3. Resume tailoring is truthful only. Reorder and reword real experience.
   Never invent skills, employers, titles, or dates. Report keywords the
   user cannot claim instead of faking them.
4. Daily cap in the profile is hard. Never exceed it to catch up.

## Onboarding, first run

1. Ask the plain questions: name, email, phone, location, work
   authorization, sponsorship need, target titles, locations, seniority,
   real skills, base resume path, daily cap, auto-submit yes or no.
2. Write answers to a temp JSON and run:
   `./venv/bin/python onboard.py --answers answers.json`
   Verify `profiles/<firstname>.json` matches what the user said.
3. Dry run: `./venv/bin/python engine.py scan --dry-run`
   Show the user the top matches. Tune target_roles, locations, skip_words,
   and min_score with them before any real run. A bad profile auto-applies
   to the wrong jobs daily, so this tuning step is the whole game.
4. If sponsorship is needed, tell the user plainly: public listings do not
   state sponsorship, so each queued job needs a posting check first.

## Daily automation

Set a weekday morning cron (about 8:15 AM user time) that runs, in order:
1. `engine.py scan` for the user's profile. New matches above min_score
   enter the queue, deduped against tracker.db so nothing applies twice.
2. For each queued match up to the daily cap: tailor the resume with
   `tailor/tailor.py` against that job description. Keep the coverage
   report. If coverage is very low, skip and log why instead of sending a
   weak application.
3. Submit only if consent gate passes. Board forms that need a browser:
   complete them with the browser, fields prefilled from the queue payload.
   Record status, timestamp, and tailored resume path in the tracker.
4. Outreach: draft recruiter email per application with `outreach/`.
   Send only with recorded consent, from the user's own mailbox.
   Follow up at most twice, 5 business days apart, then stop.
5. Reply check: search the user's mailbox for company domains and
   application subjects. Classify interview, assessment, rejection, other.
   Alert the user same day on interview or assessment. Rejections get one
   line in the daily summary, no drama.
6. Daily summary to the user: applied count with company and title list,
   replies, interviews, anything needing their decision. Silent only if
   the user asked for silence. Never invent an application or a reply;
   report only tracker and mailbox facts.

## Guardrails

- Public boards and public contact sources only. No LinkedIn scraping, no
  data brokers, no guessed recruiter emails auto-sent.
- One profile per person. Never mix two people's data, resumes, or mailboxes.
- If a board blocks or a form changes, log it, skip that job, tell the user
  in the summary. Do not retry-spam a company.
- Pause everything immediately when the user says stop, gets hired, or asks
  to review first. Set auto_submit false and disable the cron.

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

## Universal onboarding and intake

Ask country first, immigration only if relevant:
1. Country of residence, citizenships, target countries (ISO codes).
2. If every target country is a citizenship country, skip all visa
   questions. Defaults just work.
3. If a target country is not a citizenship country, ask visa status
   in that country's own terms (country pack lists the routes),
   sponsorship needed, and validity date. Record per country in
   work_authorization.
4. Salary currency follows the target country pack unless the user
   says otherwise. Resume conventions come from the pack (photo,
   length, date format).

Any link the user pastes: run `python3 intake.py <url>` with their
profile. Report ATS detected, title, company, fields mapped,
unmapped required questions, and packet status. needs_browser means
the browser step finishes the form with the packet; never report it
as blocked without climbing the ladder: CLI, user IP, browser.

New country request: create data/countries/<code>.json from an
existing pack shape, source the visa routes and boards, mark
approximate facts, then onboard normally. No code change needed.
