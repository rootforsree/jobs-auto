# OPT, STEM OPT, and H-1B hope guide

Plain summary for jobs-auto targeting. Checked Dec 23, 2026. General
information, not legal advice. Confirm with a DSO or immigration lawyer.

## The three situations

1. **F-1 OPT, first 12 months.** Work must relate to the degree. No
   employer sponsorship needed. Unemployment cap: 90 days total.
   E-Verify is not required for initial OPT.
2. **STEM OPT, 24 more months.** Degree must be on the DHS STEM list.
   Employer must be enrolled in E-Verify in good standing, sign Form
   I-983 training plan, pay like similar US workers, give at least 20
   hours a week of paid training, and be the real employer who trains
   and supervises. File Form I-765 up to 90 days before OPT ends.
   Timely filing extends work permission up to 180 days while pending.
   Unemployment cap: 150 days total across OPT plus STEM OPT.
   Evaluations at 12 months and at the end. Report job changes fast;
   new employer needs E-Verify before paid work starts and a new I-983.
3. **H-1B, new or transfer.** New H-1B from OPT needs cap registration
   and lottery selection, then a petition. Cap-gap can extend F-1
   status and OPT work permission while a timely cap petition with
   change of status is pending, now to April 1 of the H-1B fiscal year
   or H-1B start, whichever is first. A transfer is different: worker
   already counted against the cap skips the lottery. New employer
   files a certified LCA plus Form I-129. Under portability the worker
   can start when the nonfrivolous petition is properly filed, if in
   valid status. Cap-exempt employers, mainly universities and related
   nonprofits and research orgs, can petition any time. Moving from
   cap-exempt to cap-subject without ever being counted needs lottery.

## Hope score by situation

Score a target before spending an application.

- **STEM OPT applicant:** hope is real when employer employed STEM OPT
  students before (E-Verify and I-983 are routine there), posting says
  E-Verify, OPT, or sponsorship, and role relates to the degree.
  `opt_friendly.json` accepts_stem_opt yes plus posting opt_signal yes
  is the top tier. Unknown posting language at a proven STEM employer
  is still worth applying. Silence is unknown, never a no.
- **New H-1B from OPT:** hope is real only where the employer files new
  H-1B petitions. In this dataset that is sponsors_new_h1b yes, backed
  by FY2025 initial approval counts. Amazon 4,644, Meta 1,555,
  Microsoft 1,394, Google 1,050 lead. Cap-exempt universities are a
  separate real path with no lottery. STEM OPT acceptance alone does
  not prove H-1B sponsorship. Ask about cap registration before the
  March window, not after.
- **H-1B transfer:** hope is widest. Any employer willing to file an
  I-129 can take a transfer, no lottery, any month. Proven new-H-1B
  filers are likely transfer filers because it is the same petition.
  Smaller employers who never enter the lottery often still do
  transfers. Posting language like H-1B transfer, change of employer,
  or existing visa holders is a direct yes. No-sponsorship language
  still kills it.

## Where applications are wasted

- Posting says no sponsorship, will not sponsor, or must be authorized
  without sponsorship now or in future. Classifier sponsor_signal no.
  Do not apply hoping for an exception.
- Clearance required, top secret, TS/SCI, US citizens only, green card
  only. Hard gate for F-1 and most H-1B applicants.
- Staffing or consulting placement where the agency signs the I-983
  but a client trains and supervises. USCIS requires a bona fide
  employer-employee relationship. The I-983 signer must employ, train,
  and supervise. Labor-for-hire arrangements may fail STEM OPT.
  Universities warn students to avoid staffing agencies on STEM OPT
  unless the agency itself provides the training.
- Volunteer, unpaid, self-employment, or employer in name only on
  STEM OPT. All fail the rule.
- Day-1 CPT mills. CPT must be an integral part of an established
  curriculum. Graduate immediate CPT is a narrow exception. Twelve
  months or more of full-time CPT kills OPT at that degree level.
  SEVP sent stricter CPT messages in August 2026; a federal court
  stayed them nationwide on Nov 17, 2026, but the regulation did not
  change and USCIS and consular officers can still review CPT history
  at H-1B and green card stages. Programs sold on work from day one,
  mostly online, few weekends a term, are the risk pattern. School
  losing SEVP certification lands on the student.

## Posting language that signals yes

Will sponsor, visa sponsorship available, H-1B sponsorship, OPT,
STEM OPT, E-Verify, F-1 students, international graduates welcome,
H-1B transfer, change of employer, cap registration, new H-1B.
`workauth_signals.py` detects these and stores evidence phrases in
each queued packet as workauth_signal.

## How jobs-auto ranks

For profiles with sponsorship_needed or OPT work auth, engine.py
fetches the Greenhouse job description for matches, classifies it, and
adjusts score: sponsor yes +2, OPT yes +1 more, sponsor no -4,
clearance -4 more. Low-signal jobs rank down and can fall below the
queue threshold. Unknown stays neutral. Packet workauth_signal tells
the submitter how to answer sponsorship questions honestly: yes,
sponsorship will be needed, unless the profile says otherwise.

## Data files

- `opt_friendly.json`: 112 employers from ICE SEVIS 2024 Top 200 OPT
  and STEM OPT employers, curated to real operating employers,
  universities, and hospitals. Volunteer shells and small staffing or
  training firms with high OPT and near-zero STEM counts were left
  out on purpose. Fields: accepts_stem_opt, sponsors_new_h1b,
  accepts_h1b_transfer, evidence for each, E-Verify basis, counts,
  source, last_verified.
- E-Verify check: search the legal hiring entity in the official
  E-Verify employer search on e-verify.gov, status must be Open, then
  ask HR for the E-Verify Company ID and exact enrolled name. Both go
  on Form I-765 and I-983. A parent company enrollment does not prove
  a subsidiary is covered.

## Cautions in the data

- TCS and Cognizant FY2025 new H-1B approvals fell sharply. Reports
  say TCS would not hire new H-1B in the coming year after Oct 2025.
  Verify current policy.
- IBM reports in 2025 to 2026 say some international hiring paused
  despite FY2025 approvals. Verify per role.
- Counts are 2024 and FY2025 history. History proves the process is
  routine. It never promises sponsorship for a specific role or team.
- A proposed OPT fee rule in Oct 2026 is a proposal only, not in
  force as of Dec 2026 checks.

## Sources

USCIS STEM OPT page; ICE SEVIS by the Numbers 2024 Top 200 Employers
for OPT and STEM OPT Students; NFAP analysis of USCIS H-1B Employer
Data Hub FY2025; E-Verify employer search guidance; university
international office STEM OPT guidance (NC State, Berkeley, SJSU);
F1Work and law firm summaries of 2026 CPT litigation and cap-gap,
checked Dec 23, 2026.
