# H-1B sponsors: who actually sponsors, and how the engine uses it

Data file: `h1b_sponsors.json`, 152 companies, verified 2026-12-23.
Sources: USCIS H-1B Employer Data Hub FY2025 (latest complete fiscal
year, Oct 2024 to Sep 2025), DOL LCA disclosure data FY2025, NFAP
analysis Nov 2025. Past filings never guarantee sponsorship for one
specific role. Always check the posting and ask the recruiter.

## The four categories that matter

A company can be good for one friend and useless for another. Every
entry in the data file carries four booleans with evidence:

1. **accepts_stem_opt**: hires people on F-1 STEM OPT. Needs E-Verify
   enrollment and a training plan. Almost every large sponsor does
   this, because OPT costs the employer almost nothing.
2. **sponsors_new_h1b**: registers OPT holders in the March cap
   lottery. This is the scarce one. Evidence is initial-employment
   approvals in USCIS data, meaning new H-1B workers, not extensions.
3. **h1b_transfer**: hires people already on H-1B from another
   employer. No lottery, file any month. Evidence is change-of-employer
   approvals or large continuing-employment volume.
4. **cap_exempt**: university, affiliated nonprofit, nonprofit or
   government research. No lottery at all, file any month.

Ranking follows the friend, through `visa_status` in their profile:

- `stem_opt` or `h1b_new`: new-H-1B sponsors rank highest (+4),
  cap-exempt next (+3, no lottery), transfer-only sponsors lower (+1),
  rare sponsors down (-3). Lottery odds decide everything for them.
- `h1b_transfer`: any sponsor with transfer history ranks high (+3),
  cap-exempt +3. Lottery odds are irrelevant. A company that never
  registers new H-1Bs but happily transfers is still a top target.
- `other` or missing: old behavior, known sponsor +3 if
  sponsorship_needed is true.

## Top sponsors, FY2025

USCIS approved 406,335 H-1B petitions in FY2025 for 51,973 employers.
97.9% of decided petitions were approved. The top 100 employers took
33.7% of all approvals. Approved petitions, initial plus continuing:

| Company | FY2025 approvals | New H-1B approvals | Approval rate |
|---|---|---|---|
| Amazon | 13,266 | 4,644 | 98.6% |
| Meta | 6,294 | 1,555 | 99.1% |
| Microsoft | 6,258 | 1,394 | 98.3% |
| TCS | 6,139 | 846 | 94.1% |
| Google | 5,552 | 1,050 | 99.0% |
| Apple | 5,382 | 823 | 98.9% |
| Cognizant | 4,345 | 743 | 98.4% |
| Walmart | 3,233 | 478 | 99.6% |
| JPMorgan Chase | 3,068 | 553 | not checked |
| Deloitte | 3,005 | 432 | 98.8% |
| Oracle | 2,690 | 482 | not checked |
| Intel | 2,046 | 635 | not checked |
| IBM | 2,045 | 501 | not checked |
| Cisco | 1,990 | not checked | not checked |
| NVIDIA | 1,767 | 563 | not checked |
| Salesforce | 1,539 | not checked | not checked |

New H-1B approvals are the number a STEM OPT friend cares about. It
proves the company registers people in the lottery and wins. FY2025
was the first year the top four new-hire sponsors were all US tech
companies. Indian IT services firms fell hard: the top seven combined
got 4,573 initial approvals, down 37% from FY2024.

DOL LCA filings tell the same story from the other side. Certified
LCAs FY2025: Amazon 14,316, Cognizant 10,414, EY 9,436, Google 8,025,
Microsoft 7,970, TCS 7,360, Apple 6,588, Infosys 5,743, Meta 5,613.
An LCA is step one of sponsorship, filed before the petition. Counts
differ from USCIS approvals because entities and timing differ.

## Lottery odds, plain

Cap is 85,000 a year: 65,000 regular plus 20,000 for US master's
degrees. FY2026: 343,981 eligible registrations, 120,141 selected,
34.9% selection rate. USCIS selects more than 85,000 because not every
selected person files and not every petition is approved.

Since the FY2027 season the draw is wage-weighted. Higher wage level,
more entries. DHS projected selection rates: Level I about 15%,
Level II about 31%, Level III about 45%, Level IV about 61%. A US
master's degree raises every level. Plain meaning: a well-paid offer
at a company that registers you is worth far more than ten applications
to companies that never register anyone.

## Cap-exempt route

Universities, nonprofits affiliated with them, nonprofit research
organizations, and government research organizations skip the lottery
entirely under INA 214(g)(5). They file any month. Examples with real
volume: Stanford 675 approvals FY2025, University of Michigan 470,
Mayo Clinic 470, Washington University in St. Louis 395, Emory 289,
Cleveland Clinic 276. National labs: Argonne 63 new hires, Lawrence
Berkeley 50, Brookhaven 36, Fermi 36. Pay is usually lower than tech.
The trade is certainty: no lottery, ever. A cap-exempt worker can also
add a second private-sector H-1B job without the lottery while the
cap-exempt job lasts.

## Scan coverage cross-reference

At research time the engine scanned 38 boards: 24 known sponsors, 2 rare (GitLab, Instacart), 12 unknown, meaning unverified, not non-sponsor. A parallel expansion the same day grew coverage to 90 boards and 14,217 jobs, adding Ashby boards like OpenAI and Notion plus sponsor-heavy Greenhouse boards like Waymo and Zscaler, now in the data file. Strongest scanned sponsors by
FY2025 approvals: Databricks 337, Pinterest 301, Stripe 211, Airbnb
179, Twilio 161, Coinbase 147, MongoDB 100, Affirm 92, Reddit 88,
Cloudflare 87, Datadog 78, Anthropic 75, Dropbox 60, Figma 45.

Missing big sponsors and their ATS: Amazon, Meta, Google, Apple run
their own systems. Microsoft, Salesforce, Adobe, NVIDIA, Intel, Cisco
sit on Workday-class systems. None of those have public board APIs
like Greenhouse, so they need the browser submit path, not the scan.
That is the coverage gap: the biggest sponsors are exactly the ones
the scanner cannot see yet. Workday adapter is the fix on the roadmap.

One warning from the data: Affirm sponsors (92 approvals) but 23 of
100 sampled postings said no sponsorship. Company-level history is a
ranking signal, never a promise. The posting text wins.

## How to use it

- Profile field `visa_status`: `stem_opt`, `h1b_new`, `h1b_transfer`,
  or `other`. Set it in onboarding or by hand.
- `python3 engine.py scan --sponsors-only` drops every company that
  is not a known sponsor. Use it for friends who cannot waste
  applications.
- Every queued packet carries a `sponsorship` block: status,
  cap-exempt flag, filings count, and the four category booleans.
