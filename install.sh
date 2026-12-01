#!/bin/sh
# AId one-line installer for macOS and Linux:
#   curl -fsSL https://github.com/elipinals12/AId/releases/latest/download/install.sh | sh
# Downloads the right AId for this computer, puts it in the apps folder and opens it.
# AId then gets its AI model by itself (first launch only).
set -e
REL="https://github.com/elipinals12/AId/releases/latest/download"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
say() { printf '\n  %s\n' "$*"; }
get() {  # url file
  if command -v curl >/dev/null 2>&1; then curl -fL --progress-bar "$1" -o "$2"
  else wget -q --show-progress "$1" -O "$2"; fi
}

case "$(uname -s)" in
  Darwin)
    if [ "$(uname -m)" = "arm64" ]; then FILE=AId-macos.zip; else FILE=AId-macos-intel.zip; fi
    say "Downloading AId for Mac..."
    get "$REL/$FILE" "$TMP/aid.zip"
    ditto -x -k "$TMP/aid.zip" "$TMP"
    if [ -w /Applications ]; then APPS=/Applications; else APPS="$HOME/Applications"; mkdir -p "$APPS"; fi
    pkill -x AId 2>/dev/null || true
    rm -rf "$APPS/AId.app"
    mv "$TMP/AId.app" "$APPS/AId.app"
    xattr -dr com.apple.quarantine "$APPS/AId.app" 2>/dev/null || true
    say "Installed in $APPS. Opening AId..."
    open "$APPS/AId.app"
    ;;
  Linux)
    if [ "$(uname -m)" != "x86_64" ]; then
      say "Sorry: AId for Linux needs a 64-bit Intel/AMD computer for now."; exit 1
    fi
    say "Downloading AId for Linux..."
    get "$REL/AId-linux.tar.gz" "$TMP/aid.tar.gz"
    tar xzf "$TMP/aid.tar.gz" -C "$TMP"
    chmod +x "$TMP/AId"
    mkdir -p "$HOME/.local/bin"
    pkill -x AId 2>/dev/null || true
    mv -f "$TMP/AId" "$HOME/.local/bin/AId"
    say "Opening AId (it adds itself to your apps menu and desktop)..."
    nohup "$HOME/.local/bin/AId" >/dev/null 2>&1 &
    ;;
  *)
    say "This installer is for Mac and Linux. On Windows, see the AId page."; exit 1 ;;
esac
say "Done. The first time, AId downloads its brain (a few GB). A bar shows the progress."
