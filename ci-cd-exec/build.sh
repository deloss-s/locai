#!/usr/bin/env bash
# Builds the installer on this Mac and puts it into installers/. Nothing is pushed.
#   ci-cd-exec/build.sh
# 1. Installs the tools that are missing.
# 2. Deletes the build that is there, whatever it is.
# 3. Builds a new one from main as it is in this folder.
# 4. Cleans up. What makes the next build fast stays: downloaded packages and compiled libraries.
#
# push.sh reads this file too, for the settings and the functions.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
export PATH="/opt/homebrew/bin:$PATH"
# Without a UTF-8 locale makensis crashes. With CI set, nothing asks Finder to arrange the window of
# the .dmg, which can keep a build waiting forever.
export LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 CI=true

# ---- this project ----
platforms="macos"
version_file=src-tauri/tauri.conf.json
version=$(sed -n 's/^ *"version": "\(.*\)",*$/\1/p' "$version_file" | head -1)
installer() { echo "locai_${version}_aarch64.dmg"; }
# Not in the app. The packages are in package-lock.json, package.json also has the names of scripts.
not_in_app=(':!*.md' ':!docs' ':!package.json' ':!scripts')

tools() {
  npm_packages
  rust aarch64-apple-darwin
  brew_tools uv uv
  # Python, the engines and llama.cpp. Quick when they are there already.
  uv sync --quiet --project server --extra engines
  server/.venv/bin/python server/tools/fetch_llama.py
}

# The app itself is always compiled anew, the libraries stay.
clean() {
  remove dist src-tauri/target/release/bundle server/bundle
  (cd src-tauri && cargo clean -q --release -p locai 2>/dev/null) || true
}

build_macos() {
  server/.venv/bin/python server/tools/pack.py
  npx tauri build --config src-tauri/tauri.app.conf.json </dev/null
  hdiutil verify -quiet "src-tauri/target/release/bundle/dmg/$(installer macos)"
  publish "src-tauri/target/release/bundle/dmg/$(installer macos)" macos
}

# ---- the same in every project with installers ----
fail() { echo "$1" >&2; exit 1; }
say() { printf '\n== %s\n' "$1"; }

[ -n "$version" ] || fail "This project has no version"

# For every installer: the commit it was built from.
state="$(git rev-parse --absolute-git-dir)/ci-cd-exec"
mkdir -p "$state"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# <program> <Homebrew package>, and so on: installs the packages whose program is not there.
brew_tools() {
  xcode-select -p >/dev/null 2>&1 || {
    xcode-select --install || true
    fail "Command Line Tools are missing: finish the installation that has just opened, then run this again"
  }
  command -v brew >/dev/null || fail "Install Homebrew first: https://brew.sh"
  local packages=""
  while [ $# -gt 0 ]; do
    command -v "$1" >/dev/null 2>&1 || packages="$packages $2"
    shift 2
  done
  [ -n "$packages" ] || return 0
  say "Installing$packages"
  # shellcheck disable=SC2086
  brew install $packages
}

# The packages of package-lock.json.
npm_packages() {
  brew_tools node node
  [ node_modules/.package-lock.json -nt package-lock.json ] || npm ci
}

# Rust with the given targets.
rust() {
  brew_tools /opt/homebrew/opt/rustup/bin/rustup rustup
  export PATH="/opt/homebrew/opt/rustup/bin:$PATH"
  local target
  rustup default >/dev/null 2>&1 || rustup default stable
  for target in "$@"; do
    rustup target list --installed | grep -x "$target" >/dev/null || rustup target add "$target"
  done
}

# Gradle may still be writing there for a moment after a build.
remove() { rm -rf "$@" 2>/dev/null || { sleep 3; rm -rf "$@"; } || echo "Not everything could be deleted: $*" >&2; }

# Puts a finished file into installers/.
publish() { # <built file> <platform>
  local to
  to=$(installer "$2")
  mkdir -p installers
  cp "$1" "installers/$to.part"
  mv "installers/$to.part" "installers/$to"
  echo "$built_from" >"$state/$to"
}

extension() {
  case $1 in macos) echo dmg ;; windows) echo exe ;; android) echo apk ;; esac
}

build() { # [platform]...
  local platform
  [ $# -gt 0 ] || set -- $platforms
  for platform in "$@"; do
    case " $platforms " in *" $platform "*) ;; *) fail "Unknown platform: $platform. There are: $platforms" ;; esac
  done
  built_from=$(git rev-parse HEAD)
  if [ -n "$(git status --porcelain)" ]; then
    echo "Also in this build: changes that are not committed yet"
    built_from=uncommitted
  fi
  tools "$@"

  say "Deleting the old build"
  for platform in "$@"; do
    find installers -maxdepth 1 -type f -name "*.$(extension "$platform")" -print -delete 2>/dev/null || true
  done
  # Also when the build fails or is stopped.
  trap 'rm -rf "$work"; clean' EXIT
  clean
  for platform in "$@"; do
    say "Building $(installer "$platform")"
    "build_$platform"
  done
}

# push.sh needs only what is above.
[ "${BASH_SOURCE[0]}" = "$0" ] || return 0

[ "$(git branch --show-current)" = main ] || fail "Switch to main first"
build "$@"
say "Done: $version"
ls -lh installers
