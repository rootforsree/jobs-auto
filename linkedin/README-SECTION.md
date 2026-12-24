<!-- Paste into jobs-auto README.md and SKILL.md. Written Dec 23, 2026. -->

## LinkedIn recruiter names

Outreach needs a person, not just a company. `linkedin/recruiters.py`
finds recruiter and hiring-manager names, then
`outreach/email_patterns.py` turns name plus domain into one best
candidate email with a confidence level. Low confidence never
auto-sends.

Route ladder: CLI first, your Tailscale or home IP second, browser
UI last. The CLIs are linkedin-discovery-cli (people search) and
jjuanrivvera linkedin-cli (read-only job and company search), both
over LinkedIn's internal Voyager API with your own session cookies.
api-anything is the site-as-API fallback. Browser work is only for a
step that truly needs the page, captchas included, and the agent
reports what each rung returned instead of a bare "blocked".

One-time setup, about 2 minutes, then hands-off:

```
bash linkedin/install.sh
linkedin/venv/bin/linkedin login    # import cookies from your browser
linkedin/venv/bin/linkedin status   # verify
python3 linkedin/recruiters.py find Reddit --domain reddit.com
```

Cookies (`li_at`, `JSESSIONID`) stay on your machine, in the CLI
config or keyring. Never paste them in chat, never commit them.
Re-login only when LinkedIn expires the session.

Account risk, plainly: automated access can get a LinkedIn account
rate-limited or restricted. Low volume, human pacing (4 to 12 second
jittered delays), a 30-lookup daily cap, 14-day result caching, your
own account, and your own IP keep that risk small. Read-only: this
module never sends connection requests or messages.
