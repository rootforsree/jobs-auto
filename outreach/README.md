# Outreach and reply tracking

The piece of jobs-auto that runs after an application goes out. It finds
who to email, drafts the email, schedules follow-ups, and watches for
replies. It never sends email by itself.

## Files

- `outreach.py` - the module and a small CLI.
- `outreach.db` - its own SQLite database, separate from the pipeline.
  Tables: `contacts`, `messages`, `alerts`.
- `drafts/` - every drafted email as a plain text file.
- `tests/test_outreach.py` - end-to-end test, fake profile, drafts only.

## Usage

```
python3 outreach.py greenhouse-contacts reddit 8194576   # published emails in a posting
python3 outreach.py guess "Jane Recruiter" reddit.com    # low-confidence patterns
python3 outreach.py due-followups                        # threads owed a follow-up
python3 outreach.py alerts                               # undelivered alerts
python3 outreach.py classify "Next steps" "schedule a call?"   # -> interview
python3 tests/test_outreach.py                           # full test
```

The pipeline agent calls the Python functions directly:
`add_contact`, `create_draft`, `due_followups`, `record_reply`,
`pending_alerts`, `send_stub`.

## Finding recruiter and hiring manager emails: what actually works

Honest version first: there is no clean, legal, free firehose of
recruiter emails. Anyone selling one is scraping LinkedIn or reselling
broker data, both banned here. What legitimately exists:

1. **Emails the company publishes itself (high confidence).**
   Greenhouse job postings sometimes include a recruiting inbox or a
   named contact in the description. `greenhouse_job_contacts()` reads
   the public Greenhouse API and extracts those. Company careers pages
   and press pages sometimes publish `recruiting@`, `talent@`, or
   `careers@` inboxes the same way. Reality check from the Dec 23, 2026
   test: the Reddit Frontend Engineer, Ads posting published no contact
   email at all. Most postings publish nothing. Expect this source to
   hit on a minority of applications. Wider check the same day, 15
   postings sampled at each of 8 boards (Reddit, Affirm, Stripe, Figma,
   Datadog, Cloudflare, MongoDB, Airbnb): the only published emails
   found were accommodations inboxes at Figma and Airbnb and
   hr@cloudflare.com. Zero recruiter or hiring manager emails. Plan on
   published-contact outreach being rare.
2. **Named people in public role listings (medium confidence).**
   A company team page or a public talk bio may name the engineering
   manager for a team. If the company also publishes its email pattern
   somewhere (a press contact, for example), the address is a strong
   inference. Still verify before sending.
3. **Pattern guesses (low confidence, never auto-sent).**
   `pattern_guesses()` produces first.last@, flast@, first@, and
   first_last@ forms. These are stored marked `low` and the code blocks
   them from `ready_to_send` no matter what. A human must confirm the
   address some other way first. Guessing wrong emails a stranger, and
   bounces damage the friend's mailbox reputation.

What this module does not do: scrape LinkedIn, buy broker data, harvest
emails from breach dumps, or verify guesses by pinging mail servers.

Practical consequence: outreach will often go to a published recruiting
inbox, or wait until a human supplies a real contact. That is slower
than the spam tools, and it is the price of not getting the friend's
mailbox flagged.

## Drafts and the sending boundary

One short email per application: who the friend is, the role applied
for, two proof points from their profile, resume attached, one clear
ask (20 minutes, or a pointer to the right person). Drafts are saved as
files in `drafts/` plus rows in `messages`.

A draft becomes `ready_to_send` only when both are true for that friend:

1. **Their own mailbox is connected** through the Gmail connector.
   Sending as the friend from the owner's mailbox or a shared mailbox is
   not allowed. Recruiters reply to the sender, so the thread has to
   live in the friend's inbox.
2. **The friend gave explicit consent** to send outreach as them,
   recorded on their profile (`send_consent`). Applying to a job and
   emailing a recruiter are different permissions. Get both.

`send_stub()` enforces this. It returns the full payload JSON for a
`ready_to_send` row and sends nothing. The real sender step, run later
with consent, reads the payload, sends through Gmail, then sets
`status='sent'` and `sent_at`. Tests never send.

## Follow-up cadence

- Initial email sent, no reply for 5 business days: follow-up 1 draft.
- Still no reply 5 business days after that: follow-up 2 draft.
- After follow-up 2: stop forever. No third nudge.
- Any inbound reply on the thread cancels all pending follow-ups.
- Only rows with `status='sent'` start the clock. Drafts do not.

`due_followups()` returns the threads owed a draft today. The daily
pipeline calls it, creates the drafts, and the same consent gate applies
before anything sends.

## Reply tracking design

Daily check, per friend, once their mailbox is connected:

1. Gmail search scoped to companies with live applications:
   `from:(@company.com) newer_than:2d` plus subject matches on role
   titles. Company domain comes from the contacts and messages tables.
2. Skip message ids already in `messages`. For each new mail, call
   `record_reply()`, which classifies it with keyword rules:
   - `interview`: schedule a call, phone screen, availability, next
     steps, meet with, onsite, and similar.
   - `assessment`: coding challenge, take-home, HackerRank, Codility,
     CodeSignal, assessment, and similar.
   - `rejection`: not moving forward, other candidates, unfortunately,
     keep your resume on file, and similar.
   - `other`: everything else, including auto-acknowledgements.
   Priority order is interview, then assessment, then rejection, so a
   mail with live signals is never filed as a rejection by mistake.
3. `record_reply()` writes an `alerts` row. What the owner and the friend
   get told:
   - Interview or assessment: same-day alert with company, subject,
     and the ask. These have deadlines.
   - Rejection: same-day FYI, one line, application marked closed.
   - Other: quiet log entry, surfaced in the daily summary only.
4. Alerts stay `delivered=0` until the daily report sends them, so
   nothing is lost if a run dies halfway.

Classifier limits, stated plainly: keyword rules miss creative wording
and can misfire on quoted text in long threads. `other` is the safe
bucket and a human reads those. The rules are tested on sample texts in
`tests/test_outreach.py`, all four classes pass.

## Per-friend requirements checklist

Before outreach runs for a friend, collect:

- [ ] Profile: name, proof points (2 or more), contact line, resume path.
- [ ] Consent to auto-apply, and separately consent to send outreach
      email as them.
- [ ] Their Gmail connected through the Gmail connector, so sends and
      reply checks use their mailbox.
- [ ] Target roles, locations, and any companies to exclude.
- [ ] Sponsorship need, so outreach does not waste time on roles that
      cannot sponsor.

Until the mailbox and consent boxes are checked, this module still
works in draft-only mode: contacts, drafts, and follow-up planning all
run, and nothing leaves the machine.

## Email pattern inference and verification (email_patterns.py)

How a named recruiter becomes a real inbox without bought data:

1. **Name plus company** comes from anywhere public: a LinkedIn
   profile a human or agent read, a team page, a talk bio. Automated
   LinkedIn scraping is not used.
2. **One known employee email at the domain** comes from public
   sources: company contact or press pages, press releases, GitHub
   commit emails for engineering orgs, a contact email inside a job
   posting. `record_known_email()` stores it and infers the domain
   pattern. Companies run one pattern, so one real pair usually
   reveals it: jsmith@ means flast, john.smith@ means first.last.
   Two pairs pin it exactly. Contradictory pairs infer nothing.
3. **Candidates** are generated from 13 patterns (first.last, flast,
   firstl, first_last, first, f.last, last.first, first.l, lastf,
   first-last, last, fl, firstlast) with name normalization for
   accents, apostrophes, hyphenated names, middle names, suffixes,
   and multi-part surnames. Inferred pattern ranks first at score 95.
   No known pair means global frequency order, first.last first.
4. **Verification** is layered: syntax, domain MX lookup (dnspython,
   dig, or DNS-over-HTTPS), then an SMTP RCPT TO probe that reads
   250 vs 550 and disconnects before DATA. No test email is ever
   sent. A gibberish-address probe detects catch-all domains: if
   gibberish also gets 250, the domain accepts everything and SMTP
   proves nothing there.
5. **Confidence**: SMTP verified non-catch-all is high. Pattern
   inferred from a known pair plus valid MX is medium, which
   outreach.py allows to ready_to_send with the friend's consent.
   Frequency guesses stay low and blocked.
6. **Bounce handling**: first bounce marks the pattern wrong and
   offers one fallback candidate. Second bounce stops. No chain
   guessing.

Usage:

```
python3 email_patterns.py candidates "Priya Nair" reddit.com --known "John Smith=jsmith@reddit.com"
python3 email_patterns.py infer reddit.com --known "John Smith=jsmith@reddit.com"
python3 email_patterns.py verify pnair@reddit.com
python3 email_patterns.py mx stripe.com
python3 email_patterns.py known "John Smith" jsmith@reddit.com "press page"
python3 email_patterns.py resolve friend-a reddit "Priya Nair" reddit.com
python3 tests/test_email_patterns.py
```

Accuracy, honestly:

- Pattern inference from one known email is usually right. Exceptions
  are real: name collisions get numbers (jsmith2), preferred names
  differ from legal names (Bob vs Robert), married names, contractors
  on a different pattern, and a second pattern for executives.
- SMTP verification fails two ways. Catch-all domains accept every
  address, so 250 proves nothing. Google Workspace domains in
  particular often accept at RCPT time and bounce later, or reject
  probes from unknown IPs. Reddit and Stripe both run Google MX, so
  expect catch-all behavior there.
- Port 25 reality, tested live Dec 23, 2026: outbound port 25 times
  out from Root's VM (egress proxy). MX lookup works. On this machine
  verification stops at MX plus inference, and the score carries the
  ranking. The probe code is correct for a user's own machine or a
  small VPS with port 25 open.
- Free-tier verification APIs as fallback when port 25 is blocked:
  Hunter.io email verifier (free tier, limited monthly checks),
  ZeroBounce and NeverBounce (small free credit packs), AbstractAPI
  email validation (free tier). Each needs an API key from the user.
  None is wired in by default; pattern inference plus MX is the
  default path and costs nothing.
- Sending to 3-4 format variants at once is spammy: it hits
  strangers, looks like a blast, and burns the sender mailbox
  reputation. The system sends to the single best candidate and
  falls back once, only on bounce.
