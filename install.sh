#!/usr/bin/env bash
# Install macnotify into ~/.local/bin (or $PREFIX/bin) and ensure growlrrr is present.
set -euo pipefail
cd "$(dirname "$0")"
PREFIX="${PREFIX:-$HOME/.local}"
if ! command -v grrr >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    brew install moltenbits/tap/growlrrr
  else
    echo "growlrrr not found and Homebrew unavailable; install growlrrr or sends will fail." >&2
  fi
fi
make install PREFIX="$PREFIX"
case ":$PATH:" in *":$PREFIX/bin:"*) ;; *) echo "Add $PREFIX/bin to your PATH." ;; esac
"$PREFIX/bin/macnotify" doctor || true
