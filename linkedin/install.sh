#!/usr/bin/env bash
# Install the LinkedIn CLIs for jobs-auto. One-time, then hands-off.
# Route ladder: CLI first, your Tailscale/home IP second, browser last.
set -euo pipefail
cd "$(dirname "$0")"

echo "== linkedin-discovery-cli (PyPI) into ./venv =="
python3 -m venv venv
./venv/bin/pip install --upgrade pip
./venv/bin/pip install linkedin-discovery-cli
./venv/bin/linkedin --help | head -30 || true

echo "== jjuanrivvera linkedin-cli (Go) =="
mkdir -p bin
if command -v go >/dev/null 2>&1; then
  GOBIN="$PWD/bin" go install github.com/jjuanrivvera/linkedin-cli/cmd/linkedin@latest
  mv -f bin/linkedin bin/linkedin-go 2>/dev/null || true
  ./bin/linkedin-go --help | head -30 || true
else
  echo "Go toolchain not found. Trying GitHub release binary..."
  ARCH="$(uname -m)"; OS="$(uname -s | tr '[:upper:]' '[:lower:]')"
  case "$ARCH" in x86_64) ARCH=amd64;; aarch64|arm64) ARCH=arm64;; esac
  URL="https://github.com/jjuanrivvera/linkedin-cli/releases/latest/download/linkedin-cli_${OS}_${ARCH}.tar.gz"
  if curl -fsSL "$URL" -o /tmp/linkedin-go.tar.gz; then
    tar -xzf /tmp/linkedin-go.tar.gz -C bin
    mv -f bin/linkedin bin/linkedin-go 2>/dev/null || true
    ./bin/linkedin-go --help | head -30 || true
  else
    echo "Release download failed ($URL). Check the releases page at"
    echo "https://github.com/jjuanrivvera/linkedin-cli/releases"
    echo "and drop the binary at linkedin/bin/linkedin-go."
    echo "The discovery CLI above is the recruiter-name source anyway;"
    echo "the Go CLI is read-only job/company search."
  fi
fi

echo "== api-anything (site-as-API runner, optional) =="
if [ -f "$HOME/workspace/system/api-anything/api-anything-0.1.0.tgz" ]; then
  npm install -g "$HOME/workspace/system/api-anything/api-anything-0.1.0.tgz" || \
    echo "api-anything install failed; LinkedIn CLIs above still work."
  api-anything sites || true
else
  echo "Durable tarball not at ~/workspace/system/api-anything/; skipping."
  echo "Upstream: https://github.com/goodnight000/api-anything"
fi

cat <<'NEXT'

Installed. One-time login, about 2 minutes:
  1. Log in to linkedin.com in your normal browser.
  2. Run: linkedin/venv/bin/linkedin login
     Import your session cookies (li_at, JSESSIONID) when prompted.
     Cookies stay on your machine. Never paste them in chat or git.
  3. Verify: linkedin/venv/bin/linkedin status
  4. Test:   python3 linkedin/recruiters.py find Reddit --domain reddit.com

After that it runs hands-off: cached, paced, daily-capped lookups.
Account risk, plainly: automated access can get a LinkedIn account
rate-limited or restricted. Low volume, human pacing, your own
account, your own IP keeps that risk small.
NEXT
