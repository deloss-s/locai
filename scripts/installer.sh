#!/bin/sh
# Builds the app and puts its .dmg into installers/. The older one goes away only once the new one is ready.
set -eu
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/opt/rustup/bin:$PWD/node_modules/.bin:$PATH"
# With CI set, nothing asks Finder to arrange the icons of the .dmg window.
export CI=true

version=$(node -p 'require("./src-tauri/tauri.conf.json").version')
name="locai_${version}_aarch64.dmg"
server/.venv/bin/python server/tools/pack.py
tauri build --config src-tauri/tauri.app.conf.json
hdiutil verify -quiet "src-tauri/target/release/bundle/dmg/$name"
mkdir -p installers
mv "src-tauri/target/release/bundle/dmg/$name" installers/
find installers -maxdepth 1 -type f -name 'locai_*.dmg' ! -name "$name" -delete
ls -lh "installers/$name"
