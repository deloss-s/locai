#!/bin/sh
# Builds the installer and publishes it as release v<version> on the git server (origin) and on GitHub
# (origin-gh, needs gh signed in). It is the only release there: the older ones are deleted after the new
# one is complete. Their tags stay.
#   npm run release              the notes are the message of the commit that set the version
#   npm run release -- "Notes"   other notes
set -eu
cd "$(dirname "$0")/.."

version=$(node -p 'require("./src-tauri/tauri.conf.json").version')
tag="v$version"
name="locai_${version}_aarch64.dmg"
remote=$(git remote get-url origin)
server=$(printf '%s' "$remote" | sed -E 's#^https://([^/]+)/.*#\1#')
repo=$(printf '%s' "$remote" | sed -E 's#^https://[^/]+/##; s#\.git$##')
gh_repo=$(git remote get-url origin-gh | sed -E 's#^https://github\.com/##; s#\.git$##')

fail() { echo "$1" >&2; exit 1; }

# The git server's API, with the login git uses for it.
api() {
  method=$1 path=$2
  shift 2
  creds=$(printf 'protocol=https\nhost=%s\n\n' "$server" | git credential fill)
  user=$(printf '%s\n' "$creds" | sed -n 's/^username=//p')
  pass=$(printf '%s\n' "$creds" | sed -n 's/^password=//p')
  # On stdin, so that the password is not in the process list.
  printf 'user = "%s:%s"\n' "$user" "$pass" |
    curl -sS --fail-with-body -K - -X "$method" "https://$server/api/v1/repos/$repo$path" "$@"
}

[ "$(git branch --show-current)" = main ] || fail "Switch to main first"
[ -z "$(git status --porcelain)" ] || fail "Commit the changes first"
git fetch -q origin main
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || fail "Push main first: git push origin main"
gh auth status >/dev/null 2>&1 || fail "Sign in to GitHub first: gh auth login"
if commit=$(git rev-parse -q --verify "refs/tags/$tag^{commit}"); then
  [ "$commit" = "$(git rev-parse HEAD)" ] || fail "$tag is already another commit. Raise the version in src-tauri/tauri.conf.json"
fi

scripts/installer.sh
file="installers/$name"
notes=${1:-$(git log -1 --format=%B -- src-tauri/tauri.conf.json | sed '/^Co-Authored-By/d')}
git tag "$tag" 2>/dev/null || true
git push -q origin "$tag"
git push -q origin-gh main "$tag"

if ! id=$(api GET "/releases/tags/$tag" 2>/dev/null | jq -er .id); then
  body=$(jq -n --arg tag "$tag" --arg notes "$notes" '{tag_name: $tag, name: $tag, body: $notes}')
  id=$(api POST /releases -H 'Content-Type: application/json' -d "$body" | jq -er .id)
fi
for old in $(api GET "/releases/$id/assets" | jq -r --arg n "$name" '.[] | select(.name == $n) | .id'); do
  api DELETE "/releases/$id/assets/$old" >/dev/null
done
uploaded=$(api POST "/releases/$id/assets?name=$name" -F "attachment=@$file" | jq -er .size)
[ "$uploaded" = "$(stat -f %z "$file")" ] || fail "The git server got only $uploaded bytes"
for old in $(api GET "/releases?limit=50" | jq -r --arg tag "$tag" '.[] | select(.tag_name != $tag) | .id'); do
  api DELETE "/releases/$old" >/dev/null
  echo "Deleted the older release $old"
done
echo "https://$server/$repo/releases/tag/$tag"

if gh release view "$tag" -R "$gh_repo" >/dev/null 2>&1; then
  gh release upload "$tag" "$file" -R "$gh_repo" --clobber
else
  printf '%s\n' "$notes" | gh release create "$tag" "$file" -R "$gh_repo" --verify-tag --title "$tag" --notes-file - >/dev/null
fi
for old in $(gh release list -R "$gh_repo" --limit 50 --json tagName -q ".[] | select(.tagName != \"$tag\") | .tagName"); do
  gh release delete "$old" -R "$gh_repo" --yes
  echo "Deleted the older GitHub release $old"
done
echo "https://github.com/$gh_repo/releases/tag/$tag"
