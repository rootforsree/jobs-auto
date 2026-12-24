# submitter: real application submission, Greenhouse first

Consumes `ready_to_submit` queue packets from the pipeline engine and submits
them over direct HTTP, api-anything style: learn the site's own frontend
requests, replay them, no UI clicking.

## How the requests were learned

api-anything Chrome capture cannot reach the network on this VM (egress
proxy), so these were reverse engineered from public docs and page HTML,
then verified live:

- Form schema: `GET https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{id}?questions=true`
  Public, no auth. Every question, field name, type, required flag, select
  values, EEO block. Verified live 2026-12-23 on reddit job 8147559.
- Hosted submit: `POST https://job-boards.greenhouse.io/{board}/jobs/{id}`
  multipart/form-data, field names from the schema, resume as file part.
  Page HTML form action confirms the path.
- Official API submit: `POST https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{id}`
  Same fields, but needs the employer's Job Board API key (Basic Auth).
  Applicants do not have it. Not used unless a company provides one.

## Captcha reality, plainly

The hosted form mints a reCAPTCHA Enterprise token and a client fingerprint
in the live page; the server validates both behind a WAF. Plain HTTP replay
cannot mint that token, so hosted-board submits are expected to come back
`blocked_captcha`. This module detects and reports that. It never solves or
bypasses a captcha. Fallback: a human or browser agent finishes the same
prefilled packet (all field values are in the dry-run output), or the person
applies from the packet in one sitting. Some embedded/custom boards without
captcha will accept the direct POST; those return `submitted`.

There is no public Greenhouse sandbox board, so no real submit test was run.
Testing was dry-run against a live posting plus offline unit tests. No real
application was submitted for anyone.

## Usage

```
python3 submit.py dry-run <queue-packet.json>   # default, sends nothing
python3 submit.py dry-run-all                   # every packet in ../queue
python3 submit.py submit <queue-packet.json> --i-consent-checked
python3 tests/test_submitter.py
```

Pipeline integration: after engine queues a packet and tailor sets
`tailored_resume_path`, call dry-run; if `dry_run_ok`, call submit. Then read
the returned status and mirror it into tracker.db (submit.py already updates
the tracker row and writes an event on real attempts).

## Statuses

- `submitted`: confirmation seen in response. Tracker updated, applied_at set.
- `blocked_captcha`: captcha/WAF/rate block. Stop. Human or browser fallback.
- `validation_error`: form rejected fields. Fix profile/packet, re-dry-run.
- `needs_human`: unmapped required question, consent missing, dedupe hit, or
  unknown outcome after a send. Never auto-retry an unknown outcome.
- `dry_run_ok` / `dry_run_incomplete`: mapping validation only, nothing sent.

## Safety rails (in code)

Consent gate (profile `auto_submit` true + `consent_recorded_date`), daily
cap from profile, max 1 application per company per person per day, dedupe
against tracker (submitted/applied/needs_human blocks resend), dry-run
default, explicit `--i-consent-checked` for real sends, one attempt only,
per-attempt log in `logs/` with resume contents redacted (filename + bytes).

Field mapping never guesses free-text answers. Unmapped required questions
(for example "current company" when the profile lacks `current_company`)
return `needs_human` listing them. Defaults applied: EEO decline-to-answer
where offered, privacy-consent single-option select, "how did you hear"
from profile `hear_about_us` or "Company careers page".

## Accounts and OTP (Workday later)

Greenhouse needs no account. For boards that do, `accounts.py` defines:
credentials outside the repo via profile `credentials_path` (chmod 600,
password-manager references preferred, never logged), and verification-code
retrieval from the person's own mailbox. Exact Gmail queries are in
`GMAIL_CODE_QUERIES` (sender domain + code/verify subject + last 10 minutes);
the running agent executes them through the Gmail connector, or Muse Mail,
and `extract_code()` pulls the 6-digit code. No mailbox connected means
`needs_human`, the person pastes the code. Account creation only with
recorded consent.
