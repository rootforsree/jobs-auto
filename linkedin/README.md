# LinkedIn recruiter-name source

Finds recruiter and hiring-manager names at a company so outreach can
resolve a real email address: name plus domain, pattern inference,
single best candidate, confidence-gated sending. See
`../outreach/email_patterns.py` for the email half.

## Route ladder

CLI first, always. Browser UI is slow and is the last rung.

1. **linkedin-discovery-cli** (PyPI, `linkedin/venv/bin/linkedin`).
   People and company search over LinkedIn's internal Voyager API,
   authenticated with your own browser session cookies. This is the
   recruiter-name source.
2. **jjuanrivvera linkedin-cli** (Go, `linkedin/bin/linkedin-go`).
   Read-only job and company search over the same Voyager API.
   No people search, so it verifies jobs and companies, not names.
3. **api-anything**. Turns a site into callable operations learned
   from its own frontend. Bundled sites include LinkedIn. Needs a
   logged-in session capture; useful when a CLI above breaks.
4. **Your IP via Tailscale.** If the machine running this gets
   flagged, route requests out through your home IP. Residential IP,
   your own account, human pacing: that is what LinkedIn expects.
5. **Browser session, last.** Only for a step that truly needs the
   page, like a captcha token minting or an account wizard. The
   calling agent solves captchas as part of the task and reports
   what each rung returned, never a bare "blocked".

## Install

```
bash linkedin/install.sh
```

Creates `linkedin/venv`, installs linkedin-discovery-cli, builds or
downloads the Go CLI, and reinstalls api-anything from the durable
tarball when present.

## One-time login, then hands-off

Both LinkedIn CLIs use your own session cookies (`li_at`,
`JSESSIONID`). Nobody can do this step for you, and cookies must
never be pasted into chat or committed to git.

1. Log in to linkedin.com in your normal browser.
2. Run `linkedin/venv/bin/linkedin login` and follow its prompts to
   import the session cookies from your browser. They are stored in
   the CLI's own config or keyring on your machine.
3. Verify with `linkedin/venv/bin/linkedin status`.
4. Test with
   `python3 linkedin/recruiters.py find Reddit --domain reddit.com`.

After that, daily runs need nothing from you. Re-login only when
LinkedIn expires the session, usually weeks later.

Account risk, plainly: automated access can get a LinkedIn account
rate-limited or restricted. These tools use unofficial internal
endpoints. Low volume, human pacing, your own account, and your own
IP keep that risk small. The caps below exist for that reason.

## Use

```
python3 linkedin/recruiters.py status
python3 linkedin/recruiters.py setup
python3 linkedin/recruiters.py find "Reddit" --domain reddit.com \
    --greenhouse-board reddit --resolve-emails yourprofile
python3 linkedin/recruiters.py demo --domain reddit.com
```

`find` returns JSON: name, title, profile URL, company, source.
With `--resolve-emails` and `--domain`, each name also runs through
email pattern inference and lands in the outreach contacts table
with a confidence level. Low confidence never auto-sends.

When no CLI is authenticated, `find` returns `needs_setup` with the
exact steps above, plus any names the public fallback found on the
company's own team or about pages. Greenhouse postings almost never
name recruiters; the fallback checks anyway and reports honestly.

## Safety rails in code

- Human pacing: 4 to 12 second jittered delay between LinkedIn
  calls, one request in flight.
- Daily cap: 30 LinkedIn lookups per day, counted in `outreach.db`.
- Cache: results stored in `outreach.db` (`linkedin_cache`), 14-day
  TTL. Repeat lookups for the same company and keywords never
  re-hit LinkedIn.
- Read-only: search and read only. No connection requests, no
  messages, no InMail from this module.
