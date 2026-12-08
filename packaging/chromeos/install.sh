#!/usr/bin/env bash
# Install the Chess Helper desktop app in ChromeOS's Linux development
# environment (Crostini, Debian).
#
#   bash install.sh            # newest release
#   bash install.sh 26.2.0     # a specific version
#
# The Linux app only sees windows inside the Linux container. For chess in
# the Chrome browser, use the Chess Helper Chrome extension instead.
set -euo pipefail

REPO="Ecl4ts/Chess-Analyzer"
WANT="${1:-}"

case "$(uname -m)" in
  x86_64 | amd64) ARCH=amd64 ;;
  aarch64 | arm64) ARCH=arm64 ;;
  *)
    echo "Unsupported processor: $(uname -m). Builds exist for x86_64 and arm64." >&2
    exit 1
    ;;
esac

for tool in curl python3; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "Installing $tool…"
    sudo apt-get update -qq
    sudo apt-get install -y -qq "$tool"
  fi
done

echo "Looking up the ${WANT:-newest} Chess Helper release for $ARCH…"
URL="$(
  curl -fsSL -H "Accept: application/vnd.github+json" "https://api.github.com/repos/$REPO/releases?per_page=30" |
    WANT="$WANT" ARCH="$ARCH" python3 -c '
import json, os, sys
want, arch = os.environ["WANT"], os.environ["ARCH"]
for release in json.load(sys.stdin):
    tag = release.get("tag_name") or ""
    # Desktop releases are tagged v<version>; the extension has its own tags.
    if not tag.startswith("v") or release.get("draft") or release.get("prerelease"):
        continue
    if want and tag != "v" + want.lstrip("v"):
        continue
    for asset in release.get("assets") or []:
        name = asset.get("name") or ""
        if name.endswith("_" + arch + ".deb"):
            print(asset["browser_download_url"])
            sys.exit(0)
sys.exit(1)
'
)" || {
  echo "No .deb for $ARCH was found in the releases${WANT:+ for version $WANT}." >&2
  echo "ARM builds start with the first release after 26.2.0; see https://github.com/$REPO/releases" >&2
  exit 1
}

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
echo "Downloading $URL"
curl -fL --progress-bar -o "$TMP/chess-helper.deb" "$URL"
sudo apt-get install -y "$TMP/chess-helper.deb"

cat <<'EOF'

Chess Helper is installed. Start it from the ChromeOS launcher (Linux apps)
or run: chess-helper

Limits inside the Linux container:
  * It can only read boards shown by Linux apps (for example a browser you
    installed in Linux), not boards in the ChromeOS Chrome browser.
  * Global hotkeys are Windows-only; use the overlay buttons and the window.
For chess sites in Chrome, install the Chess Helper Chrome extension instead.
EOF
