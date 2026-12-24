# Browser submit: one ready packet, hands-off

These are the exact steps a Muse browser agent follows to take one
ready packet from `queue/*.json` and finish the application with no
human help. One packet per task. One submit click per packet. Plain
rules, no guessing, no blind retry.

## Copy-paste brief template

Copy this block as the browser task brief. Replace `{packet_path}`
with the real packet path. Nothing else changes.

```text
Submit one job application hands-off.

Packet: {packet_path}
Instructions: ~/workspace/jobs-auto/submitter/BROWSER_SUBMIT.md

1. Read the instructions file in full before you open any page.
2. Follow it step by step for this one packet only.
3. Solve any captcha the form shows you as part of this task, in the
   browser session itself. Do not use a captcha solver service.
4. Click submit once only. Never retry a submit blind.
5. Report back exactly in the report format at the end of the
   instructions file: final status, confirmation text or failure
   reason, screenshot path, and the tracker update you made.
```

## What a packet looks like

The engine writes packets with `build_packet` in `../engine.py`.
Lever and Ashby packets from `lever.py` and `ashby.py` use the same
top-level shape with different `form_fields` keys. Read the packet you
were given. Do not assume a field exists.

Top-level fields:

- `status`: must be `ready_to_submit` before you start.
- `created_at`: when the engine queued the packet, UTC.
- `person`: the applicant name. It must match a profile in
  `../profiles/*.json` by exact `name`.
- `company`: board or company slug, for example `reddit`.
- `title`: job title.
- `url`: the job or apply URL. Greenhouse packets carry the job page
  URL, so you may need one click on the Apply button to reach the
  form. Lever and Ashby packets carry the apply URL directly.
- `job_id`: stable id, for example `greenhouse:reddit:8147559`,
  `lever:{site}:{id}`, or `ashby:{board}:{id}`.
- `source`: `greenhouse`, `lever`, `ashby`, or another ATS name.
- `location`, `score`: match facts. You do not type these anywhere.
- `auto_submit`: consent flag copied from the profile.
- `consent_recorded_date`: date consent was recorded, or null.
- `form_fields`: the values you type. Engine packets carry
  `first_name`, `last_name`, `email`, `phone`, `location`,
  `work_authorization`, `sponsorship_needed`, `resume_path`,
  `tailored_resume_path`, `cover_letter_path`, `linkedin_url`, and
  `github_url`. Lever packets carry `name`, `email`, `phone`,
  `location`, `org`, `urls[LinkedIn]`, `urls[GitHub]`,
  `resume_path`, and `comments`. Ashby packets carry
  `_systemfield_name`, `_systemfield_email`, `_systemfield_phone`,
  `_systemfield_linkedin`, and `resume_path`.
- `submitter_notes`: pipeline notes. Read them. They do not override
  this file.

The profile in `../profiles/` is the second source of truth. It holds
`daily_apply_cap`, `auto_submit`, `consent_recorded_date`, and extra
answer fields such as `current_company`, `hear_about_us`,
`website_url`, `preferred_name`, and `credentials_path`. The answer
bank is the profile plus any `answer_bank` object in the profile or
packet, if one is present. If an answer is in neither place, you do
not have it. See the custom question rule in step 9.

Paths in a packet can be relative to `~/workspace/jobs-auto/`.
Resolve them from there. The tracker is `../tracker.db`. Screenshots
and logs go in `submitter/logs/`.

## Route ladder

Use routes in this order. Do not skip a rung to save time.

1. CLI and API first. Before any browser work, run the checks that
   need no browser: the tracker queries in step 2, and for Greenhouse
   packets `python3 submit.py dry-run {packet_path}` from this
   folder. The dry run maps every field against the live form schema
   and lists unmapped required questions. If the dry run already
   shows a question you cannot answer, stop as `needs_human` before
   you open a page. Listing and form-schema APIs are public and
   fine to call. Employer-keyed submit APIs are not yours to use:
   no Greenhouse Job Board API key, no Lever `?key=` POST, no Ashby
   `applicationForm.submit`, no SmartRecruiters Application API.
   A direct HTTP submit is allowed only when the dry run is clean
   and the board shows no captcha, which is rare on hosted boards.
   In every other case the browser session earns the captcha token
   and the browser does the submit.
2. The person's own IP next, if flagged. If the form or bot check
   flags the current egress IP (403 page, DataDome block, Ashby spam
   rejection, repeated captcha loop), stop that attempt, record
   `blocked_captcha`, and report that the retry needs the person's
   Tailscale or home IP route. A retry on a new route is a new task
   with a fresh brief. It is never a silent second try inside the
   same task.
3. Browser last, and browser is the submit route. The hosted form in
   a real browser session is the normal way an application goes in.
   Fill it at a human pace. Do not spoof fingerprints, do not use
   solver services, do not spray volume. The daily cap exists so
   this never looks like spam.

## Main procedure

### Step 1. Load the packet and the profile

1. Read `{packet_path}` in full.
2. Find the profile in `../profiles/*.json` whose `name` equals
   packet `person` exactly. If there is no match, stop:
   `needs_human`, reason "profile not found".
3. Confirm packet `status` is `ready_to_submit`. If it is anything
   else, stop and report the status you found. Do not resubmit a
   packet that already finished.
4. Note `company`, `title`, `job_id`, `source`, and `url`. You will
   check the live page against these values in step 4.

### Step 2. Preconditions. All four must pass before any page opens

Run these checks in order. A failed check ends the task. Record the
outcome in the tracker as described in the failure section, then
report. Do not open the apply page to "just look" after a failed
check.

1. Consent. Profile `auto_submit` is true AND profile
   `consent_recorded_date` is set. Check the profile, not only the
   packet copy. If either is missing, stop: `needs_human`, reason
   "consent gate: auto_submit or consent_recorded_date not set".
   Account creation on Workday needs the same consent. No recorded
   yes means no application and no account.
2. Daily cap. Count today's applications for this person in
   `../tracker.db`: rows with status `applied` or `submitted` and
   `applied_at` starting with today's UTC date. The cap is profile
   `daily_apply_cap`, default 10. If the count is at or over the
   cap, stop and leave the packet `ready_to_submit` for tomorrow.
   Write an event, not a failure status. Also enforce max 1
   application per company per person per day: if this person
   already applied to packet `company` today, stop the same way.
3. Dedupe. Query the tracker for this `person` plus `job_id`. If a
   row exists with status `applied`, `submitted`, `already_applied`,
   or `needs_human`, stop: `already_applied` for the first three,
   and leave `needs_human` untouched for the last one, because a
   human still owns that row. Never send a second application to
   the same job. A `blocked_captcha` or `validation_error` row
   means a past attempt failed before acceptance; proceed only if
   this brief is the fresh retry for that row, and say so in your
   report.
4. Tailored resume. `form_fields.tailored_resume_path` is set and
   the file exists and is not empty. If it is null or missing, stop:
   `needs_human`, reason "tailored resume missing". Do not silently
   fall back to the base `resume_path`. A human can approve the base
   resume in a new brief. Record the resume filename and byte count
   for your report. Never copy resume contents into a log.

Useful queries. Run them against `../tracker.db` with the packet
values filled in:

```sql
SELECT id, status, applied_at FROM applications
WHERE person = '<person>' AND job_id = '<job_id>';

SELECT COUNT(*) FROM applications
WHERE person = '<person>' AND status IN ('applied', 'submitted')
AND substr(applied_at, 1, 10) = date('now');

SELECT COUNT(*) FROM applications
WHERE person = '<person>' AND company = '<company>'
AND status IN ('applied', 'submitted')
AND substr(applied_at, 1, 10) = date('now');
```

`date('now')` in SQLite is UTC, which matches how `applied_at` is
written. Keep it that way so the cap count stays honest.

### Step 3. Dry-run the mapping where a CLI exists

1. Greenhouse packet: run `python3 submit.py dry-run {packet_path}`
   from `~/workspace/jobs-auto/submitter/`. Read `unmapped_required`
   and `rail_blocks`. Any entry there is a stop before the browser:
   unmapped required questions mean `needs_human` with the question
   list, and a rail block means you recheck step 2.
2. Lever or Ashby packet: there is no dry-run command. You enumerate
   the questions in the browser in step 5 instead, before you type
   anything.
3. A clean dry run sends nothing. It only proves the fields map.

### Step 4. Open the apply URL and verify the posting

1. Open packet `url` in the browser.
2. If you land on a job description page, click the Apply button
   once to reach the form.
3. Verify the page is the packet's job: company matches, title
   matches, and the job id in the URL matches the last part of
   packet `job_id` where the URL carries one. If the page shows a
   different job, stop: `needs_human`, reason "page does not match
   packet", with the title and URL you actually saw.
4. Posting-closed signs: a 404, a "no longer accepting
   applications" or "position filled" banner, the Apply button
   gone, or a redirect to a generic careers page with no form. Any
   of these means stop: `posting_closed`. Take a screenshot first.
5. Work at a human pace from here. One form, one pass, no rapid
   reloads. Reloading a half-filled form can lose answers and can
   trip bot checks.

### Step 5. Read every question before you type

1. Scroll the whole form once. List every field label, which ones
   are required, and the options on every select, radio, and
   checkbox group.
2. Sort each question into one of three buckets:
   - Standard field: name, email, phone, location, links, resume,
     cover letter. Fill from the packet in step 7.
   - Known custom question: the answer bank holds a truthful answer.
     Fill it in step 9.
   - Unknown required question: no truthful answer in the packet,
     the profile, or the answer bank. This stops the application
     before submit. See step 9.
3. Optional unknown questions stay blank. Blank is truthful.
   Invented is not.

### Step 6. Upload the tailored resume early where the ATS parses it

Resume parsing prefills fields on Lever, Ashby, and Workday. Upload
first, then verify, so the parser works for you instead of
overwriting your typing.

1. Lever, Ashby, Workday: upload `tailored_resume_path` before you
   fill text fields. Wait for the parse to finish. Then check every
   prefilled value against the packet: name spelling, email, phone,
   location, LinkedIn, current company and title, work dates,
   education. Fix every mismatch by typing the packet value. Parser
   output is a draft, never the truth. On Lever this verify pass is
   mandatory: the parse is good and still wrong often enough to
   matter.
2. Greenhouse, Workable, SmartRecruiters: fill fields first, upload
   the resume when you reach the resume field. Greenhouse does not
   reliably prefill from the file.
3. Confirm the uploaded filename on screen matches the tailored
   resume filename. If the form rejects the file (size, type), that
   is `validation_error` with the exact message. Resume caps to
   know: Workable 5 MB, Ashby 50 MB, SmartRecruiters 2 MB per
   attachment in API mode.
4. Cover letter: upload `cover_letter_path` only if the packet sets
   one. If the form requires a cover letter and the packet has
   none, stop: `needs_human`. Do not write a cover letter inside
   this task.

### Step 7. Fill the standard fields from the packet

Type packet values exactly. Check the email address character by
character; a typo there loses every reply.

- First name, last name, or full name: from `form_fields`. Use
  `preferred_name` from the profile only where the form asks for a
  preferred name.
- Email: `form_fields.email`. On Workday, the account email from
  the vault entry, which can be a plus-addressed alias. See the
  Workday section.
- Phone: `form_fields.phone`, in the format the form accepts. Add
  the country code if the form asks for one and the packet number
  carries it.
- Location or candidate location: `form_fields.location`.
- LinkedIn, GitHub, portfolio or website: packet `linkedin_url` and
  `github_url`, profile `website_url`. Leave a link blank if the
  packet has none. Never guess a profile URL.
- Current company: profile `current_company` only. Missing means
  the question is unknown. See step 9.
- How did you hear about us: profile `hear_about_us`, else
  "Company careers page". If it is a select, pick the closest true
  option, for example "Company website" or "Careers page". Never
  pick a referral or an event that did not happen.
- Privacy or data consent: a single-option agree or consent select
  or checkbox gets accepted. That is permission to process the
  application. Marketing email opt-ins stay unchecked unless the
  profile says otherwise.

### Step 8. Work authorization and sponsorship, word for word

These two answers decide knockout screening. Use the packet and
profile values exactly as recorded. Never soften, never flip.

1. "Are you authorized to work in the US" or similar: answer from
   `form_fields.work_authorization` and profile `work_auth`.
2. "Will you now or in the future require sponsorship" or similar:
   answer from `form_fields.sponsorship_needed` and profile
   `sponsorship_needed`. True means Yes. False means No.
3. If the form words the question in a way the recorded values do
   not clearly answer, for example a specific visa class or a
   citizenship requirement, treat it as unknown. Step 9 applies.
4. If either value is missing from packet and profile, stop:
   `needs_human`. Never infer work status from a name, a school, or
   a resume.

### Step 9. Custom questions: answer bank only, never invent

1. Answer a custom question only from the packet, the profile, or
   the answer bank, and only with the truthful recorded answer.
   Salary expectations, start date, relocation, years of experience,
   clearance, licenses, "why this company" text: if the bank holds
   it, use it as written. Light formatting to fit the field is
   fine. New facts are not.
2. A required question with no recorded answer stops the
   application before submit. Mark `needs_human`, list every
   unknown question verbatim in the tracker notes and your report,
   screenshot the form, and leave the form unsubmitted. The person
   answers once, the answer joins the bank, and a fresh brief
   retries. This is the system working, not a failure to hide.
3. Optional unknown questions stay blank, per step 5.
4. Select and radio options: pick the option that matches the
   recorded answer. If no option matches truthfully, the question
   is unknown. Do not pick the closest wrong answer on a knockout
   question.
5. Free-text boxes with a recorded answer: paste the bank text.
   Do not draft new essays in this task.

### Step 10. EEO and voluntary disclosures: decline

1. Gender, race, ethnicity, veteran status, disability status, and
   similar demographic questions: choose "Decline to answer",
   "Prefer not to answer", "I don't wish to answer", or the
   closest decline wording the form offers.
2. If a demographic question is required and offers no decline
   option, stop: `needs_human`, naming the question. Never infer
   an answer from the person's name, photo, or history.
3. The one exception: the profile records an explicit EEO choice
   the person made. Then use exactly that choice.

### Step 11. Review pass before captcha and submit

1. Scroll the full form top to bottom. Read every value you entered
   against the packet.
2. Confirm: name, email, phone, location, links, resume filename,
   work authorization, sponsorship, every custom answer, EEO
   declines, consent checkbox state.
3. Confirm no required field is empty and no parser-filled field
   still holds a wrong value.
4. Screenshot the completed form or review page. Save it under
   `submitter/logs/` with the naming rule in step 13. On Workday
   the review page screenshot is mandatory.

### Step 12. Captcha: solve it in this session, as part of the task

1. Complete the captcha the form presents, in the browser, as part
   of this task. Checkbox, image grid, slider, or invisible check:
   do what the widget asks, at a human pace.
2. Solve it yourself in the session. No solver services, no token
   replay from another session, no fingerprint spoofing. The token
   must come from the session that submits.
3. If the challenge loops, keeps rejecting correct answers, or the
   site shows a hard block page, stop. That is `blocked_captcha`.
   Screenshot it, record it, report it. Do not retry in a loop and
   do not burn the person's email on repeated attempts. The route
   ladder in this file names the next move: a fresh brief on the
   person's Tailscale or home IP route.
4. A rate limit page or a 429 response is also `blocked_captcha`
   for tracker purposes. Stop and report. Waiting and retrying
   inside the same task is still a blind retry.

Per-ATS captcha and form notes:

- Greenhouse: reCAPTCHA Enterprise runs invisibly on the hosted
  form and mints its token in the live page, behind a WAF. That is
  why plain HTTP replay fails and why you are in the browser. If a
  visible challenge appears, solve it in session. Field names on
  the form match the public schema from the dry run, and EEO
  questions arrive as a separate demographic block. Decline there
  too. No account, no email code.
- Lever: hCaptcha gates the hosted form. Solve it in session right
  before submit, because tokens expire. Resume upload parses and
  prefills, so the step 6 verify pass is mandatory on Lever.
  Question cards are the custom questions; answer from the bank or
  stop. No account, no email code. Application posts are rate
  limited, so one clean submit matters.
- Ashby: invisible reCAPTCHA plus Ashby spam protection, with four
  employer levels from Strict to No Protection. Strict can reject
  real candidates, and headless-looking sessions get flagged as
  possible spam. Use the real headed browser session you were
  given. If Ashby rejects the submit as possible spam, that is the
  stop rule: record `blocked_captcha`, screenshot the message, and
  stop. Do not resubmit rapidly, do not change the email to dodge
  the check, do not retry in the same task. Repeat-application
  limits by email are employer-set, so a second try can lock the
  person out. Custom questions are not in any public API; you read
  them on the page in step 5. Resume parse autofill runs on upload;
  verify it like Lever.
- Workable: Cloudflare Turnstile on submit. It usually clears in a
  real browser with one click or on its own. Single page form, no
  account. Resume cap 5 MB. If Turnstile loops, `blocked_captcha`
  and stop.
- SmartRecruiters: no form captcha and no account on the hosted
  one-click apply, but a DataDome device check sits in front of it.
  The form lives in shadow DOM, so fields can look missing to a
  quick scan; look again before you declare a field absent. If
  DataDome shows a block or a challenge you cannot clear in
  session, `blocked_captcha` and stop. The Application API needs
  the employer's key. Do not use it.
- Workday: captcha varies by tenant, mostly on signup. Full
  procedure in the Workday section below.

### Step 13. Submit once, then capture proof

1. Click Submit once. Then wait. Forms take seconds. Do not click
   again because a spinner is slow, and do not refresh the page.
2. Read the result page. Success wording looks like "Application
   submitted", "Thank you for applying", "We have received your
   application", or a confirmation number. Capture the confirmation
   text verbatim, including any confirmation or requisition number.
3. Screenshot the confirmation page. Save screenshots under
   `~/workspace/jobs-auto/submitter/logs/` named
   `{safe_person}__{safe_job_id}__confirmation.png`, where safe
   means every run of non-alphanumeric characters replaced with a
   hyphen, the same rule the engine uses for packet filenames.
   Failure screenshots use `__failure.png` in place of
   `__confirmation.png`. Keep the full path for the tracker and
   your report.
4. If the page shows field errors instead, read them exactly. That
   is `validation_error`, unless you cannot tell whether the
   application went through. Unclear outcome after a submit click
   is `needs_human`, never a second click. A human checks the
   confirmation email and the tracker first.
5. If the site says the person already applied, or a duplicate
   application exists, that is `already_applied`. Screenshot it.
   Do not try a different email to get around it.
6. A confirmation email can lag. The page text is the proof you
   capture. Do not wait on the inbox to call a clear confirmation
   page a success, and do not call a silent page a success without
   one.

### Step 14. Update the tracker and the packet

The tracker is the source of truth. Update it in the same task,
before you report. Check the live schema first with `.schema` if
anything looks off; the tables are `applications` (id, person,
company, title, url, job_id, source, location, status, score,
tailored_resume_path, packet_path, applied_at, created_at, notes)
and `events` (id, application_id, person, kind, detail, created_at).

On success:

```sql
UPDATE applications
SET status = 'applied',
    applied_at = strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'),
    tailored_resume_path = '<tailored_resume_path>',
    notes = 'confirmation: <confirmation text verbatim> | screenshot: <screenshot path>'
WHERE person = '<person>' AND job_id = '<job_id>';

INSERT INTO events (application_id, person, kind, detail, created_at)
VALUES ((SELECT id FROM applications
         WHERE person = '<person>' AND job_id = '<job_id>'),
        '<person>', 'submitter:applied',
        '<company> <title> | confirmation: <short confirmation> | screenshot: <screenshot path>',
        strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'));
```

Then write the result back into the packet file: set `status` to
`applied`, add `applied_at`, `confirmation_text`, and
`screenshot_path`. Keep the packet file. It is the audit record.
Never put a password, a one-time code, or resume contents in the
tracker, the packet, a log, or your report. Filename and byte count
only.

## Failure taxonomy: exact tracker updates

Every failure gets a status, a note with the exact reason, an event
row, and a failure screenshot where a page was involved.
`applied_at` stays null on every failure except the
`already_applied` case noted below. The event kind is always
`submitter:<status>`. The update shape is the same each time:

```sql
UPDATE applications
SET status = '<status>', notes = '<exact reason> | screenshot: <path or none>'
WHERE person = '<person>' AND job_id = '<job_id>';

INSERT INTO events (application_id, person, kind, detail, created_at)
VALUES ((SELECT id FROM applications
         WHERE person = '<person>' AND job_id = '<job_id>'),
        '<person>', 'submitter:<status>', '<exact reason>',
        strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'));
```

Also mirror the status into the packet file `status` field, with a
`failure_reason` field holding the same exact reason.

The five failure statuses:

1. `blocked_captcha`. The captcha, WAF, DataDome check, Ashby spam
   check, or a rate limit stopped the submit, or the challenge
   looped. Notes name the check (reCAPTCHA Enterprise, hCaptcha,
   Turnstile, DataDome, Ashby spam) and the page text you saw.
   Nothing was submitted, as far as the page shows. Next move is a
   fresh brief on the person's Tailscale or home IP route, or a
   human finish. Never a same-task retry loop.
2. `validation_error`. The form rejected fields and clearly did not
   accept the application: required field empty, bad format, file
   too large, answer outside the allowed options. Notes quote the
   error text verbatim and name the field. The fix lands in the
   profile or packet, the dry run passes again, and a fresh brief
   retries. If you cannot tell whether the application was
   accepted, this is not `validation_error`. It is `needs_human`.
3. `needs_human`. A person must decide or supply something: unknown
   required question (list each one verbatim), consent gate failed,
   tailored resume missing, profile not found, page does not match
   the packet, required cover letter missing, EEO question with no
   decline option, no mailbox connected for a code, SMS MFA, locked
   account, or an unknown outcome after a submit click. Notes say
   exactly what the human must supply or check. A `needs_human` row
   blocks resend in the dedupe check until a human clears it.
4. `already_applied`. The tracker already held `applied`,
   `submitted`, or `already_applied` for this person and job, or
   the site reported a duplicate application. If the tracker row
   already has `applied_at`, keep it. If the site reported the
   duplicate and the tracker has no date, set status
   `already_applied`, leave `applied_at` null, and note the site
   message verbatim plus "original date unknown". Never apply
   again under a different email.
5. `posting_closed`. The posting is gone or closed: 404, closed
   banner, no Apply button, redirect to a generic careers page.
   Notes quote the banner or record the redirect target. Screenshot
   required. No retry; the engine will not requeue a closed job for
   this person because the tracker row exists.

Two stops are not failures and keep status `ready_to_submit`: daily
cap reached, and max 1 per company per day reached. Write an event
with kind `submitter:deferred` and the reason, leave the packet
ready, and report the deferral. Tomorrow's run picks it up.

No blind retry rule, stated once for all statuses: one submit click
per packet per task. A retry needs a changed input (new answer, fixed
field, new route, human clearance) and a fresh brief that names the
change. An unknown outcome is checked by a human, never resent.

## Workday section

Workday is per employer. Each tenant
(`{tenant}.{wdN}.myworkdayjobs.com/{site}`) has its own Candidate
Home account, its own wizard, and its own screening questions.
Budget 3 to 6 minutes of browser time. Everything in the main
procedure still applies: consent, cap, dedupe, tailored resume,
answer bank only, EEO decline, submit once, capture proof, update
the tracker.

The account factory is `workday.py` in this folder. Before any
Workday browser task, run it and follow its output:

```bash
python3 workday.py listings <company-or-url> --search "<role>"
python3 workday.py account-plan <company-or-url> --profile ../profiles/<person>.json
python3 workday.py vault-status --person "<person>"
```

`workday.py` resolves the tenant (registry or any pasted Workday
URL), fetches listings and job detail over the public CXS JSON
endpoint, owns the per-person per-tenant vault record outside the
repo (generated 24+ char unique password, plus-address alias
`name+wd-{tenant}@domain`, account state machine not_created ->
creating -> email_verify_pending -> active, session cookie file with
expiry), emits the exact creation steps and failure taxonomy below
as a plan, and checks resume-parse output field by field with
`verify_parsed_fields()`. This section is the human-readable spec;
`workday.py` is the executable form. Where they differ, fix the doc.

### Account: reuse first, create only with consent

1. Check the vault before you create anything. Profile
   `credentials_path` points to the credentials file outside the
   repo, shape `{"workday": {"email": "...", "password_ref":
   "vault:..."}}`, with per-tenant entries where they exist:
   platform, tenant or company, login email, password reference,
   created date, session cookie file, status. Resolve a
   `password_ref` through the secure vault flow at login time only,
   for this tenant only. Never log a password, never put one in
   chat, a packet, or a report. If the credentials file is group or
   world readable, note it in your report; chmod 600 is the floor.
2. Session reuse: if a stored session for this person and tenant
   exists, open the tenant apply URL with it and confirm you land
   signed in as the right person. Reuse beats re-login. If the
   session is dead, sign in with the vault email and password. Ask
   for a one-time code only if the tenant demands one.
3. No account yet: create one only when step 2 consent passed.
   Creating an account in a person's name without recorded consent
   is out of bounds. One tenant account creation at a time per
   person.
4. Account email: the monitored mailbox for this person. Plus
   addressing (`name+jobs-{company}@gmail.com`) keeps every code
   and confirmation filterable in one inbox. A few legacy systems
   reject plus signs; then use the base address and record that in
   the vault entry.
5. Password: generated, 24 or more characters, unique to this
   tenant, from a secure generator. Store it through the vault
   flow the moment the account exists, with tenant, login email,
   and created date. A password that exists only in your session
   is a lost account.
6. Security questions, if the tenant asks: answer from the answer
   bank only, and store the answers in the vault entry. No recorded
   answer means `needs_human`. Never invent a mother's maiden name.
7. If signup shows a captcha, solve it in session per step 12. If
   it hard-blocks, `blocked_captcha`, mark the tenant in your
   report, and stop. No retry loop on account creation; repeated
   failed signups lock emails.

### Email one-time code: exact Gmail pattern

Many tenants send a verification link or code at signup, and some
ask again at sign-in. Fetch the code from the person's own Gmail
through the Gmail connector. Muse Mail works the same way if the
tenant mails the Muse address. No mailbox connected means
`needs_human`: the person pastes the code. Do not guess codes.

Run these exact searches, with `{domain}` replaced by the sender
domain, usually `myworkday.com`:

```text
from:{domain} (subject:code OR subject:verify OR subject:verification OR subject:confirm) newer_than:10m
from:{domain} ("verification code" OR "security code" OR "one-time") newer_than:10m
```

1. Poll every 20 seconds, up to 10 minutes. Match the sender domain
   to the tenant before you trust a message. Read only the
   verification mail for this tenant.
2. Extract the code: a 6-digit code near the words code, OTP,
   verify, verification, or pin wins; else the first standalone
   6-digit number; else a 4-digit code. This is `extract_code()` in
   `accounts.py`. Use the code once, then discard it. Never log it,
   never store it.
3. Verification link instead of a code: open the link in the same
   browser session, then return to the wizard tab. A link opened
   in a different session can verify the account and still strand
   your wizard.
4. Session timeouts during the code wait are real. If the wizard
   session died while you polled, sign in again with the vault
   password and restart the wizard for this job. The dedupe check
   still protects you: nothing was submitted yet.
5. No code after 10 minutes: `needs_human`, reason "no code email
   found in last 10 minutes", with the queries you ran. Do not
   request code after code; resend buttons rate-limit and lock.

### SMS MFA is a hard stop

If the tenant requires a text message code or phone MFA at signup
or sign-in, stop: `needs_human`, reason "tenant requires SMS MFA".
No burner numbers, no VOIP tricks, no asking the person to relay
codes inside this task. The person completes that tenant by hand,
or the tenant stays manual.

### The wizard, step by step

1. Open the job's apply URL signed in. Choose "Autofill with
   Resume" and upload the tailored resume. Wait for the parse.
2. My Information: verify name, email, phone, address, and links
   against the packet. Fix every parser error.
3. My Experience: verify every parsed work entry (company, title,
   start and end dates, current-job flag), every education entry,
   and the resume file itself. Languages and skills do not
   autofill on Workday; add them only from the profile or answer
   bank. Delete parser entries that are wrong or duplicated rather
   than leaving them. Parsed data is verified field by field, or
   the application carries errors the person never wrote.
4. Application Questions: screening questions from the answer bank
   only. Sponsorship, location, salary, licenses: recorded answer
   or `needs_human`. Knockout answers reject instantly and can look
   like bot detection. They are employer rules. Your recorded
   truthful answer stands either way.
5. Voluntary Disclosures and Self Identify: decline options per
   step 10.
6. Review page: read the whole summary against the packet.
   Screenshot the review page to `submitter/logs/` with the
   `__failure.png` naming swapped for `__review.png`. Fix anything
   wrong by going back a step, never by submitting and hoping.
7. Submit once. Capture the confirmation text and any confirmation
   number, screenshot the confirmation page, update the tracker
   per step 14.
8. If the wizard errors mid-flow and you cannot tell whether a
   submission landed, `needs_human` with the exact page text. Check
   Candidate Home application status only as read-only evidence for
   the human. Do not submit a second time to find out.

## Report format

End every task with this report. Short, exact, no filler.

```text
Packet: {packet_path}
Person: <person> | Company: <company> | Title: <title> | Job: <job_id>
Final status: applied | blocked_captcha | validation_error |
  needs_human | already_applied | posting_closed | deferred (cap)
Confirmation text: <verbatim, or none>
Confirmation number: <number, or none>
Screenshot: <full path, or none>
Resume uploaded: <filename> (<bytes> bytes)
Tracker update: applications.status=<status>, applied_at=<value or
  null>, event kind=submitter:<status>
Failure reason: <exact reason and verbatim page or error text, or none>
Unknown questions: <verbatim list, or none>
Next move: <none, or the one changed input a fresh brief needs>
```

Never include a password or a one-time code in the report. If a
precondition stopped you before the browser, say which check, quote
the values you found, and confirm no page was opened and nothing was
submitted.
