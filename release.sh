#!/bin/sh
# FT-991A Companion
# Copyright (C) 2026  Charles W. Powell, NK8O
# SPDX-License-Identifier: GPL-3.0-or-later
#
# release.sh VERSION  -- commit everything, and make it a public release. It works like the one of k3panel:
#
#     sh release.sh            # asks for the version
#     sh release.sh 2.0.1      # or give it here ("2.1" means 2.1.0)
#     sh release.sh 2.1.0rc1   # a release candidate: GitHub marks it as a pre-release
#
# You work on the branch dev. This sets __version__ in ft991a-companion.py, commits whatever is pending, pushes dev, and
# brings main up to it. GitHub then sees a version on main that has no tag (.github/workflows/build.yml), builds the
# installers, and publishes them as the release vVERSION. If one of the builds fails, nothing is published: correct it on
# dev, and run this again with the same version. (If it was only a hiccup at GitHub: "Re-run failed jobs" on its page.)
#
# It stops, and changes nothing, if you are not on dev, if that version has been released, or if main has something that
# dev has not.
set -eu

VERSION="${1:-}"
if [ -z "$VERSION" ]; then
  printf 'Release version (e.g. 2.0.1): '
  read -r VERSION
fi
VERSION="${VERSION#v}"
if printf '%s\n' "$VERSION" | grep -Eq '^[0-9]+\.[0-9]+(rc[0-9]+)?$'; then        # 2.1 -> 2.1.0
  VERSION="$(printf '%s\n' "$VERSION" | sed -E 's/^([0-9]+\.[0-9]+)/\1.0/')"
fi
if ! printf '%s\n' "$VERSION" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+(rc[0-9]+)?$'; then
  echo "error: '$VERSION' is not a version such as 2.0.1 or 2.1.0rc1" >&2; exit 2
fi

cd "$(git rev-parse --show-toplevel)"
PROGRAM=ft991a-companion.py

branch="$(git rev-parse --abbrev-ref HEAD)"
[ "$branch" = "dev" ] || { echo "error: on '$branch', expected dev (git checkout dev)" >&2; exit 1; }

echo ">> fetching origin"
git fetch origin --tags -q
if git rev-parse -q --verify "refs/tags/v$VERSION" >/dev/null 2>&1; then
  echo "error: version $VERSION has been released already -- use a higher one" >&2; exit 1
fi
if [ "$(git rev-list --count origin/main --not dev)" != "0" ]; then
  echo "error: main on GitHub has commits that are not on dev." >&2
  echo "       Bring them in first (git merge origin/main, on dev), then run this again." >&2
  exit 1
fi

# the one place where the version is kept
if ! grep -q "^__version__ = \"$VERSION\"" "$PROGRAM"; then
  echo ">> setting __version__ = \"$VERSION\""
  perl -i -pe "s/^(__version__ = )\"[^\"]*\"/\${1}\"$VERSION\"/" "$PROGRAM"
fi
grep -n "^__version__" "$PROGRAM"
grep -q "^__version__ = \"$VERSION\"" "$PROGRAM" || { echo "error: could not set the version in $PROGRAM" >&2; exit 1; }

# "## Unreleased" in the changelog becomes this version
if grep -q "^## Unreleased" CHANGELOG.md; then
  echo ">> CHANGELOG: Unreleased -> $VERSION"
  perl -i -pe "s/^## Unreleased.*/## $VERSION/" CHANGELOG.md
fi
grep -q "^## $VERSION" CHANGELOG.md || echo "   (note: CHANGELOG.md says nothing about $VERSION)"

if [ -n "$(git status --porcelain)" ]; then
  echo ">> committing on dev:"
  git status --short
  git add -A
  git commit -q -m "Release $VERSION"
else
  echo ">> nothing new to commit on dev"
fi

echo ">> pushing dev"
git push -u origin dev

if [ "$(git rev-parse origin/main)" = "$(git rev-parse dev)" ]; then
  echo ">> main has all of this already, so GitHub starts nothing new. To try the build of $VERSION again, open the last run at"
  echo "     https://github.com/cwpowell/FT-991a-Companion/actions"
  echo "   and choose Re-run failed jobs."
  exit 0
fi

echo ">> bringing main up to dev, and pushing it (this starts the build and the release)"
trap 'git checkout -q dev' EXIT
git checkout -q main
git merge -q --ff-only dev
git push origin main

echo
echo ">> done. The build takes some minutes. Watch it at:"
echo "     https://github.com/cwpowell/FT-991a-Companion/actions"
echo ">> the release will appear at:"
echo "     https://github.com/cwpowell/FT-991a-Companion/releases/tag/v$VERSION"
