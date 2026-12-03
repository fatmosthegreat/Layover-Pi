#!/bin/bash
# Publishes a new Layover-Pi version. On your computer, from the repo, with everything committed:
#
#   deploy/release.sh v0.1.1
#
# 1. Packages the current commit as layover-pi-<version>.tar.gz and tags it.
# 2. Writes the version and the package's SHA-256 into docs/install (the one-line installer) and commits that.
# 3. Pushes, and publishes the package as a GitHub release. The installer only runs a package whose
#    fingerprint matches, so a swapped or broken download is refused.
set -euo pipefail
version=${1:?usage: deploy/release.sh v0.1.1}
[[ $version =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Version must look like v0.1.1" >&2; exit 1; }
cd "$(dirname "$0")/.."
[ -z "$(git status --porcelain)" ] || { echo "Commit or stash your changes first." >&2; exit 1; }
git rev-parse -q --verify "refs/tags/$version" >/dev/null && { echo "$version already exists." >&2; exit 1; }

name="layover-pi-$version"
out="$(mktemp -d)/$name.tar.gz"
git archive --format=tar.gz --prefix="$name/" -o "$out" HEAD   # leaves out what .gitattributes marks export-ignore
sum=$(sha256sum "$out" | cut -d' ' -f1)
git tag -a "$version" -m "Layover-Pi $version"

sed -i -e "s/^VERSION=.*/VERSION=\"$version\"/" -e "s/^SHA256=.*/SHA256=\"$sum\"/" docs/install
git commit -q -m "Installer: $version" docs/install
git push -q origin HEAD "$version"
gh release create "$version" "$out" --title "Layover-Pi $version" --verify-tag \
  --notes "Install or update on the Pi: \`curl -fsSL https://fatmosthegreat.github.io/Layover-Pi/install | sudo bash\`

SHA-256 of $name.tar.gz: \`$sum\`"
echo "Released $version ($sum). The installer picks it up once GitHub Pages has updated (about a minute)."
