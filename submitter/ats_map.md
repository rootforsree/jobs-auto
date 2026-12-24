# ATS landscape map for jobs-auto submission

Researched 2026-12-23. Live checks run the same day where noted.
Direction: turn each ATS UI into a direct CLI/API the agent calls.
Create accounts where needed, fetch OTP codes from the person's email,
never bug the user per application once consent is recorded.

Hard truth first: listing APIs are public and easy on most platforms.
Submission APIs are employer-keyed almost everywhere. The applicant-side
submit path is the hosted form, and nearly every hosted form now sits
behind a captcha or bot check. So the winning architecture is:
public API for scan and form structure, real browser session for the
final submit, answer bank for questions, vault for accounts, mailbox
for OTP. Pure headless HTTP submission works almost nowhere in 2026.

## Platform by platform

### Lever
- Listings: public, no key. `GET https://api.lever.co/v0/postings/{site}?mode=json`
  (EU boards: api.eu.lever.co). Live check: palantir returned 315 postings.
  Full description, salaryRange, workplaceType in one call. Page with
  limit/skip, max 100 per page.
- Form structure: hosted apply page is server-rendered HTML. Field names
  and question cards (`cards[{uuid}][fieldN]`) parse directly. Live check
  on a Palantir posting: 7 question cards, standard fields name, email,
  phone, location, org, urls[LinkedIn/GitHub/Portfolio], resume, comments.
- Submit endpoint: documented `POST /v0/postings/{site}/{id}?key=APIKEY`
  needs the employer's key. Applicants do not have it. Hosted form POST
  is gated by hCaptcha (h-captcha-response field verified live).
  Application POSTs rate limited, docs warn to handle 429; about 2/sec.
- Account: none. Email OTP: none. Resume parse: yes, upload prefills form.
- Adapter: `lever.py` in this folder. Listings, form parse, dry-run
  mapping done and tested. Real submit runs in the browser session that
  earns the hCaptcha token.
- Expected submit success with real browser + answer bank: 85-90%.
  Failures are mostly unanswerable custom questions, not the mechanics.

### Ashby
- Listings: public, no key.
  `GET https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true`
  Live check: ramp returned 178 jobs in one call, with compensation.
- Form structure: NOT in the public API. applicationFormDefinition needs
  the employer's authenticated API. The apply page is a JS SPA calling
  internal GraphQL (/api/non-user-graphql). Standard system fields are
  predictable (_systemfield_name/email/resume/phone/linkedin). Custom
  questions must be read in the browser at apply time.
- Submit: applicationForm.submit needs employer key. Hosted form gated by
  invisible reCAPTCHA plus Ashby spam protection, 4 employer levels from
  Strict to No Protection. Strict can reject real candidates. Headless
  bundled Chromium gets flagged as possible spam; real headed browser is
  the reliable route. Repeat-application limits by email are employer-set.
- Account: none. Email OTP: none. Resume parse autofill: yes.
  Resume max 50 MB, autofill text search up to 16 MB.
- Adapter: `ashby.py` in this folder. Listings, standard form, dry-run
  mapping done and tested.
- Expected submit success with real browser: 75-85%. Spam check variance
  by employer is the main loss.

### Workday (deep dive below)
- Listings: undocumented but stable public JSON. `POST https://{tenant}.{wdN}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs`
  limit capped at 20 per page, one query caps at 2,000 postings, total
  only on first page. Detail: GET same base plus externalPath.
  No key, no login, no CSRF for listings. Origin/Referer headers help
  on tenants behind Cloudflare/Akamai.
- Submit: no applicant API. Per-employer tenant, Candidate Home account
  per employer, multi-step wizard, resume parse that often needs fixing,
  employer screening questions, voluntary disclosures.
- Account: yes, one per employer. Email verification: employer-set,
  verification email or code on many tenants. Captcha: varies by tenant,
  some signup flows challenge. Bot defenses: Cloudflare/Akamai in front
  of many tenants; no documented auto-apply detection in Workday itself,
  rejections usually come from employer knockout rules.
- Expected submit success: 50-70% fully hands-off per application after
  account exists; account creation itself is the fragile step.

### SmartRecruiters
- Listings: public. `GET https://api.smartrecruiters.com/v1/companies/{slug}/postings?status=PUBLISHED`
  No description in list response; detail call per posting.
- Submit: documented Application API (GET configuration, POST
  /postings/{uuid}/candidates, status endpoint) is keyed for customers
  and partners, OAuth scope candidate_applications_manage. Anonymous
  calls return 401. Hosted one-click apply SPA has no account wall and
  no form captcha (verified by third-party testing 2026), but sits
  behind a DataDome device check, so browser-driven only, shadow-DOM
  form. Attachments base64 in API mode, 2 MB per file.
- Account: none for hosted apply. Email OTP: none observed.
- Rate limits: adaptive throttling, 8 concurrent requests max, 429 past it.
- Expected submit success via real browser: 70-80%. Best unexplored
  channel after Greenhouse/Lever/Ashby because volume is huge in
  enterprise hourly hiring.

### iCIMS
- Listings: no public JSON API. HTML search pages
  `careers-{company}.icims.com/jobs/search?ss=1&pr=0&in_iframe=1`,
  job detail via schema.org JSON-LD on each job page.
- Submit: account required, one per employer portal, multi-step wizard,
  often iframed inside the company careers site. Documentation is
  login-gated. Treat confident third-party claims with suspicion.
- Email OTP: varies by employer. Captcha: varies.
- Expected submit success: 40-60% hands-off. Build only if a target
  employer list demands it.

### Taleo (Oracle)
- Listings: no public API. searchResults pages step by 25, job pages
  viewRequisition with org/cws/rid params. Some tenants lack usable
  JSON-LD; HTML parsing required.
- Submit: username and password per employer, several pages, My Jobpage
  and My Submissions for status. Legacy UX, prescreening questions drive
  instant disqualification.
- Expected submit success: 40-55%. Shrinking share as customers migrate
  to Oracle Recruiting Cloud. Low priority.

### Jobvite
- Listings: no public API documented. `jobs.jobvite.com/{company}/jobs`
  HTML list, JSON-LD on each job page.
- Submit: no account needed (job-seeker account cannot apply anyway),
  multi-step form plus optional screening. Knockout rejection documented
  to send no email, so tracker must not wait for a rejection message.
- Expected submit success via browser: 65-75%. Small share, simple form.

### Workable
- Listings: public. `GET https://apply.workable.com/api/v3/accounts/{slug}/jobs`
  plus widget API variants. Popular with startups and European companies.
- Submit: single page, no account, optional profile after applying.
  Resume cap 5 MB, other uploads 20 MB. Cloudflare Turnstile on submit
  observed in adapter testing; real browser clears it.
- Expected submit success via real browser: 75-85%. Worth building
  early: 18% of tech-leaning career sites in one Dec 2026 index.

## Market share: three lenses, do not mix them

1. Tech and scale-up career sites (FormalDraft index, 17,419 sites,
   2026-12-03, seeded toward Greenhouse/Lever/Ashby, enterprise
   under-counted): Greenhouse 31.2%, Ashby 20.4%, Workable 18.0%,
   Lever 11.4%. Those four = 81% of that universe.
2. Large employers verified by portal (State of ATS 2026, 713 employers):
   Workday 38.6%, Greenhouse 13.3%, SAP SuccessFactors 8.1%,
   Oracle 6.3%, iCIMS 6.3%, Lever 1.5%, Ashby 1.4%.
3. Posting volume (Crawlora, 1,128,909 postings, July 2026):
   Workday 63.2%, SmartRecruiters 17.9%, Greenhouse 10.3%, Ashby 2.2%.
   Lever under-crawled there, ignore its row.
4. US openings (Rolev, 4.05M openings, Dec 2026): Workday 23.2%,
   Greenhouse 4.6%, Lever 1.4%, Ashby 1.3%.

Reading: for tech job seekers, Greenhouse + Ashby + Lever + Workable
cover the large majority of target companies and all four are
account-less single-page forms. Workday dominates enterprise volume
and is the expensive one. SmartRecruiters dominates high-churn
enterprise postings.

## Workday deep dive and exact automation plan

Why it is hardest:
- Per-company tenants: {tenant}.{wd1..wd12}.myworkdayjobs.com/{site}.
  No shared account today (Workday announced a unified candidate
  account for early 2027; not live yet).
- Account creation per employer: email, password, sometimes security
  questions, email verification link or code depending on tenant.
- Heavy JS wizard: My Information, My Experience (work history,
  education, skills, documents), Application Questions, Voluntary
  Disclosures, Self Identify, Review. Resume parser misreads fields;
  languages and skills do not autofill; parsed data must be verified
  field by field before submit.
- Bot defenses: Cloudflare/Akamai on many tenants, tenant-configured
  captcha on some signup flows, session timeouts during OTP waits.
- Knockout questions (sponsorship, location, salary, licenses) reject
  instantly and look like bot detection but are employer rules.

Plan, browser-first, API where it helps:
1. Scan via CXS JSON API (no browser). Dedupe by jobReqId + tenant.
2. First application to a tenant: browser driver creates Candidate Home
   account with vault credentials (below), email = monitored alias.
   Poll mailbox for verification link/code with a 10-minute window,
   click or type it in the same browser session. If captcha appears,
   it must pass in the real browser; if it hard-blocks, mark tenant
   manual and move on, never retry-loop.
3. Store session cookies per person per tenant in the vault; reuse for
   later applications to the same employer. Re-login with vault
   password when session dies; OTP again only if tenant demands it.
4. Apply flow: Autofill with Resume using tailored PDF, then verify
   every parsed field against profile (name, dates, titles, education),
   fix mismatches, answer screening questions from answer bank only,
   disclosures from profile defaults, review page screenshot saved to
   tracker, submit, capture confirmation number.
5. Direct API replay for submission: not viable. The wizard is stateful,
   token-bound, tenant-customized, and behind bot checks. Do not build it.
6. Throughput guardrails: one tenant account creation at a time per
   person, human-paced form filling, daily cap from profile, stop on
   any fraud or integrity warning.

Feasibility rating: listings 9/10, account creation 6/10, repeat
application to known tenant 7/10, first application end to end 5/10.
Budget 3-6 minutes of browser time per Workday application vs under
1 minute for Greenhouse/Lever/Ashby/Workable.

## Account vault design

- One vault per person, local to their machine or their Muse:
  `~/.jobs-auto/vault/{person}/` with file permissions 600, never in
  git, never in the repo, excluded by .gitignore as a second guard.
- Contents: per-site entries {platform, tenant_or_company, login_email,
  password, created_at, session_cookie_file, status}. Passwords are
  generated 24+ chars, unique per site, from a CSPRNG. Store encrypted
  at rest with a key from the OS keychain where available; plaintext
  JSON with 600 perms is the floor, not the goal.
- Secure storage path: Muse secure vault / connector credential store
  when running under Muse; local encrypted file when standalone.
  The agent reads a credential only for its exact site, only at login.
- Email alias strategy: one monitored mailbox per person. Use plus
  addressing (name+jobs-{company}@gmail.com) or a dedicated alias
  domain so every OTP and confirmation lands in one inbox, filterable
  by company. Applications use the alias; recruiter replies still reach
  the person. Warn: a few legacy systems reject plus signs; fallback
  is the base address, recorded in the vault entry.
- Mailbox connection: person's Gmail connector is the reliable path
  (search by sender domain + code regex, read only verification and
  reply mail). Muse Mail forwarding works if the person forwards or
  uses a Muse address as the application email, but then employer mail
  goes to Muse first; fine for OTP, weaker for recruiter threads.
  Recommendation: Gmail connected, alias filters, OTP read scoped to
  the tenant being created, codes never logged or stored after use.
- OTP handling: poll every 20 seconds up to 10 minutes, match sender
  domain to tenant, extract 4-8 digit code or verification link, use
  once, discard. SMS OTP: not automated; tenants requiring phone MFA
  get marked manual. No burner numbers, no VOIP tricks.
- Consent record: profile auto_submit + consent_recorded_date gates
  account creation too. Creating accounts in someone's name without
  that recorded yes is out of bounds.

## ToS and rate-limit posture

- Reading public listing APIs: intended use, cache daily, identify
  with a clear User-Agent, a few requests per second max.
- Submitting on behalf of the applicant with recorded consent: this is
  the applicant applying through an agent. No platform publishes an
  applicant-agent API; hosted-form terms generally ban bots and
  automated access in boilerplate. Practical posture: human-paced,
  real browser, daily caps, truthful data, stop on any block, never
  solve or bypass captchas with solver services, never spoof
  fingerprints to defeat bot checks. Volume spray is what gets
  accounts and IPs flagged; 10 tailored a day does not look like that.
- Employer-keyed APIs (Lever POST, Ashby applicationForm.submit,
  SmartRecruiters Application API): do not use without the employer's
  key. There is no legitimate applicant-side key.

## Prioritized roadmap

1. Greenhouse (building now): tech share leader, account-less.
2. Ashby (adapter done): 20% of tech sites, account-less, spam check
   is the only real gate.
3. Lever (adapter done): 11% of tech sites, account-less, hCaptcha in
   real browser passes.
4. Workable: 18% of tech sites, account-less, Turnstile in real
   browser. Next build, same pattern as Lever.
5. SmartRecruiters: huge posting volume, no account, DataDome means
   real browser, shadow-DOM form work needed.
6. Workday: biggest enterprise volume, most expensive. Build after
   1-4 prove the loop; vault + OTP + session reuse per tenant.
7. Jobvite: simple, small. Opportunistic.
8. iCIMS, Taleo: account-per-employer legacy. Only on demand.

Expected hands-off success once built, real browser, answer bank full:
Greenhouse 85-90%, Lever 85-90%, Workable 75-85%, Ashby 75-85%,
SmartRecruiters 70-80%, Jobvite 65-75%, Workday 50-70%,
iCIMS 40-60%, Taleo 40-55%. Remaining failures are mostly custom
questions with no truthful answer in the bank, which correctly stop
the application instead of guessing.

## Sources

- Lever Postings API docs: https://github.com/lever/postings-api
- Ashby public posting API: https://developers.ashbyhq.com/docs/public-job-posting-api
- Ashby custom careers page and submit API: https://developers.ashbyhq.com/docs/creating-a-custom-careers-page
- Ashby spam protection levels: https://getplumly.com/blog/how-to-apply-on-ashby
- Ashby headless spam flagging: https://github.com/davamix/assisted-job-apply/commit/ce5e721d227773d50dd431d26d8d52fb8c8f86f3
- Workday CXS endpoint: https://cleanfeeds.dev/workday-jobs-api/
- Workday account and flow: https://www.oaki.io/blog/auto-apply-workday-jobs
- Workday detection reality: https://www.argoapply.com/blog/does-workday-detect-auto-apply-what-actually-gets-you-through
- SmartRecruiters Application API: https://developers.smartrecruiters.com/docs/application-api-1
- SmartRecruiters submit viability testing: https://github.com/privacydied/job-application-skill/commit/53660be9a6975b3449e2e3ec0b8dd843d159198f
- Account requirements by ATS: https://scoutify.com/integrations/
- Public API comparison across 33 ATS: https://cleanjobdata.com/articles/ats-public-job-postings-api-list
- Tech site share: https://formaldraft.com/blog/which-ats-do-companies-use
- Large employer share: https://socket.dev/npm/package/@withresumeai/ats-data/overview/1.2.0
- Posting volume share: https://crawlora.net/blog/job-market-runs-on-workday-2026
- US openings share: http://rolev.ai/reports/employer-ats-market-share
- Live checks 2026-12-23: Lever palantir 315 postings with form parse,
  Ashby ramp 178 postings. Adapter tests in lever.py and ashby.py.
