# Sponsorship job sources and board coverage

Updated 2026-12-23. Rule: real hope beats volume. Boards of companies
known not to sponsor, or US-person/export-control employers, stay out
even when posting counts are huge. Wasted applications are the enemy.

## Scan coverage now

90 boards: 52 Greenhouse, 3 Lever, 24 Ashby, 6 Workable,
5 SmartRecruiters. Test scan 2026-12-23: 14,217 jobs fetched,
104 EXAMPLE matches at score 4+, up from 8,333 jobs and 75 matches.

Endpoints, all public, no auth:
- Greenhouse: boards-api.greenhouse.io/v1/boards/<slug>/jobs
- Lever: api.lever.co/v0/postings/<slug>?mode=json
- Ashby: api.ashbyhq.com/posting-api/job-board/<slug>
- Workable: apply.workable.com/api/v1/widget/accounts/<slug>
- SmartRecruiters: api.smartrecruiters.com/v1/companies/<id>/postings

Added 2026-12-23, each verified live with posting count in engine.py
comments: 24 Greenhouse (waymo 306, zscaler 320, braze 389, oscar 161,
asana 115, klaviyo 114, fivetran 172, intercom 165, boxinc 131,
zoominfo 78, smartsheet 75, zocdoc 62, pagerduty 47, mixpanel 43,
flatironhealth 39, newrelic 39, 6sense 34, launchdarkly 29,
recursionpharmaceuticals 26, salesloft 20, ginkgobioworks 16,
dialpad 15, doximity 14, customerio 12), 24 Ashby (openai 885,
harvey 329, sierra 194, cognition 188, ramp 178, notion 174,
perplexity 152, baseten 116, supabase 78, modal 73, elevenlabs 70,
1password 61, render 48, vanta 39, replit 31, linear 30, workos 29,
coder 23, anyscale 21, pika 12, secureframe 12, midjourney 10,
drata 7, railway 7), Lever anchorage 9, Workable goglobal 51,
SmartRecruiters AveryDennison 433 and EVERSANA1 202.

Excluded on purpose: spacex (3,634 postings, US-person ITAR roles),
rocketlab (583, export control), lucidmotors (614), defense boards,
BoschGroup SmartRecruiters (4,855, mostly non-US postings).

## Sponsor tags

engine.py SPONSOR_TAGS tags each board: h1b_new, h1b_transfer,
stem_opt. Evidence levels: strong (USCIS approvals found), reported
(on a reported-sponsor list), likely (unverified sponsor history).
Scoring: a profile with sponsorship_needed gets +2 at strong boards,
+1 at reported boards. Packets carry sponsor_tags.

Strong evidence found 2026-12-23, USCIS H-1B Employer Data Hub via
compiled FY2024-FY2026 dataset: OpenAI 622 approvals, Waymo 544,
Zscaler 142 in FY2026, Anthropic 300, Datadog 228, Spotify 283,
Notion 23 in FY2025 with 6 new-employment, Klaviyo listed with FY2025
approvals. Ramp and Palantir: reported sponsor lists, no count checked.

STEM OPT honesty: it needs employer E-Verify enrollment plus Form
I-983 training plan. No public bulk E-Verify employer list was
verified, so stem_opt is tagged likely at best. H-1B transfer is the
same petition as new H-1B without the lottery, so transfer evidence
follows new-H-1B evidence.

## Reference data sources, not daily scan

- USCIS H-1B Employer Data Hub: authoritative approvals and denials
  per employer per fiscal year, CSV export by year. Annual freshness.
  Use to upgrade sponsor tags from likely to strong. Compiled mirror:
  Kaggle/HuggingFace US H-1B Sponsors FY2024-FY2026, 97,403 employers.
- DOL OFLC LCA disclosure data: every Labor Condition Application,
  quarterly cumulative Excel, about 780k filings FY2025. Shows intent
  and wage, not grants. dol.gov blocks scripted clients with 403;
  download in a browser or use a mirror. Reference only.
- H1BGrader, MyVisaJobs: employer sponsor history and salary pages,
  no clean public API found. Reference lookup per company only.
- E-Verify employer search: web lookup, no bulk API verified.
  Per-company check before a STEM OPT application.
- Simplify: H-1B filter and GitHub lists flagging no-sponsor roles.
  No public API. The GitHub lists are readable as reference.
- Handshake: employer-answered sponsor and OPT/CPT filters, gated
  behind school accounts. Not CLI usable.
- Wellfound, Otta/Welcome to the Jungle: sponsorship filters exist in
  UI, no clean public API verified. Reference only.
- NeverApply jobs API: paid API with visa_sponsorship_offered filter
  and visa_types_supported field, 1.1M jobs. Clean endpoint exists
  but needs a paid key. Optional future fetcher if the owner approves cost.

## Next upgrades

1. Join USCIS compiled CSV against board list, upgrade tags with real
   approval counts, drop boards with zero approvals in 3 years.
2. Read sponsorship wording inside job descriptions during tailoring;
   a posting that says no sponsorship kills that application early.
3. Workday tenants for the biggest sponsors (Amazon, Google, Microsoft,
   Capital One) via the browser-submit route, since they have no
   public board API in this scan.
