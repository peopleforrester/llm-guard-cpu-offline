#!/usr/bin/env bash
# ABOUTME: Decides whether a push or pull request needs the test jobs: prints tests=false when every
# ABOUTME: path changed between two commits is Markdown or under docs/, and tests=true otherwise.
set -euo pipefail

if [ -z "${1:-}" ] || [ -z "${2:-}" ]; then
  echo "usage: changes.sh <base> <head>" >&2
  exit 2
fi
base="$1"
head="$2"

git cat-file -e "$head^{commit}"

# The first push of a branch names an all-zero commit before it, and a force push names one the
# clone no longer holds. Neither gives a range to read, so the change is taken to need the tests.
if [[ "$base" =~ ^0+$ ]]; then
  echo "no commit before this push: the test jobs run" >&2
  echo "tests=true"
  exit 0
fi
if ! git cat-file -e "$base^{commit}" 2>/dev/null; then
  echo "$base is not a commit in this clone: the test jobs run" >&2
  echo "tests=true"
  exit 0
fi

# --no-renames lists a moved file under both names, so code moved into docs/ still counts as code.
tests=false
while IFS= read -r -d '' path; do
  case "$path" in
    *.md | docs/*) ;;
    *)
      echo "needs the test jobs: $path" >&2
      tests=true
      ;;
  esac
done < <(git diff --name-only --no-renames -z "$base" "$head")

[ "$tests" = true ] || echo "only Markdown or docs/ changed between $base and $head: no test job runs" >&2
echo "tests=$tests"
