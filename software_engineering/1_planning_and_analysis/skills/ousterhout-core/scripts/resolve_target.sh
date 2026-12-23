#!/usr/bin/env bash
# Resolve a design-review target to base/head commits.
#
# Usage: resolve_target.sh <pr-number | #pr-number | branch-name>
#
# PR:     head = PR head commit (fetched from origin if missing locally),
#         base = merge-base(PR base branch, head)
# Branch: head = branch tip (local, else origin/<branch>),
#         base = merge-base(main, head), preferring origin/main
#
# Prints KEY=VALUE lines (values shell-quoted with %q):
#   KIND LABEL TARGET_DESC HEAD_REF HEAD_SHA BASE_REF BASE_SHA COMMITS
#   PR_NUMBER PR_URL PR_TITLE HEAD_IS_CHECKED_OUT
set -euo pipefail

arg="${1:-}"
if [[ -z "$arg" ]]; then
  echo "usage: resolve_target.sh <pr-number|branch>" >&2
  exit 2
fi

root=$(git rev-parse --show-toplevel)
cd "$root"

have_commit() { git cat-file -e "$1^{commit}" 2>/dev/null; }
slug() { printf '%s' "$1" | tr -c 'A-Za-z0-9._-' '-' | sed 's/--*/-/g; s/^-//; s/-$//'; }

pr_number="" pr_url="" pr_title=""

if [[ "$arg" =~ ^#?[0-9]+$ ]]; then
  kind=pr
  pr_number="${arg#\#}"
  if ! command -v gh >/dev/null 2>&1; then
    echo "error: gh CLI is required to review a PR number" >&2
    exit 1
  fi
  IFS=$'\t' read -r head_sha base_name merge_sha pr_url head_name pr_title < <(
    gh pr view "$pr_number" --json headRefOid,baseRefName,mergeCommit,url,headRefName,title \
      --jq '[.headRefOid, .baseRefName, (.mergeCommit.oid // "-"), .url, .headRefName, .title] | @tsv')
  if [[ -z "${head_sha:-}" ]]; then
    echo "error: could not read PR #$pr_number with gh" >&2
    exit 1
  fi
  if ! have_commit "$head_sha"; then
    git fetch --quiet origin "pull/$pr_number/head" 2>/dev/null || true
  fi
  if ! have_commit "$head_sha"; then
    git fetch --quiet origin "$head_name" 2>/dev/null || true
  fi
  if ! have_commit "$head_sha"; then
    echo "error: PR head commit $head_sha is not available locally and could not be fetched" >&2
    exit 1
  fi
  # Refresh the base branch so the merge-base is the real fork point.
  git fetch --quiet origin "$base_name" 2>/dev/null || true
  if git rev-parse --verify -q "origin/$base_name" >/dev/null; then
    base_ref="origin/$base_name"
  elif git rev-parse --verify -q "$base_name" >/dev/null; then
    base_ref="$base_name"
  else
    echo "error: PR base branch '$base_name' not found locally or on origin" >&2
    exit 1
  fi
  head_ref="pull/$pr_number/head"
  label="pr-$pr_number"
  target_desc="PR #$pr_number ($pr_title)"
else
  kind=branch
  if git rev-parse --verify -q "$arg^{commit}" >/dev/null; then
    head_ref="$arg"
  elif git rev-parse --verify -q "origin/$arg^{commit}" >/dev/null; then
    head_ref="origin/$arg"
  else
    git fetch --quiet origin "$arg" 2>/dev/null || true
    if git rev-parse --verify -q "origin/$arg^{commit}" >/dev/null; then
      head_ref="origin/$arg"
    else
      echo "error: branch '$arg' not found locally or on origin" >&2
      exit 1
    fi
  fi
  head_sha=$(git rev-parse "$head_ref^{commit}")
  if git rev-parse --verify -q origin/main >/dev/null; then
    base_ref=origin/main
  elif git rev-parse --verify -q main >/dev/null; then
    base_ref=main
  else
    echo "error: no 'main' or 'origin/main' to compare against" >&2
    exit 1
  fi
  label="branch-$(slug "$arg")"
  target_desc="branch $arg vs $base_ref"
fi

base_sha=$(git merge-base "$base_ref" "$head_sha") || {
  echo "error: no merge-base between $base_ref and $head_sha" >&2
  exit 1
}
# A merged PR's head is already in the base branch: diff against the base as it was
# just before the merge (first parent of the merge commit).
if [[ "$kind" == pr && "$base_sha" == "$head_sha" && "${merge_sha:--}" != "-" ]]; then
  have_commit "$merge_sha" || git fetch --quiet origin "$merge_sha" 2>/dev/null || true
  if have_commit "$merge_sha^1"; then
    base_sha=$(git merge-base "$merge_sha^1" "$head_sha")
    base_ref="$merge_sha^1"
  fi
fi
if [[ "$base_sha" == "$head_sha" ]]; then
  echo "error: head $head_sha has no commits beyond $base_ref" >&2
  exit 1
fi
commits=$(git rev-list --count "$base_sha..$head_sha")
checked_out=no
[[ "$(git rev-parse HEAD)" == "$head_sha" ]] && checked_out=yes

for kv in \
  "KIND=$kind" "LABEL=$label" "TARGET_DESC=$target_desc" \
  "HEAD_REF=$head_ref" "HEAD_SHA=$head_sha" "BASE_REF=$base_ref" "BASE_SHA=$base_sha" \
  "COMMITS=$commits" "PR_NUMBER=$pr_number" "PR_URL=$pr_url" "PR_TITLE=$pr_title" \
  "HEAD_IS_CHECKED_OUT=$checked_out"; do
  printf '%s=%q\n' "${kv%%=*}" "${kv#*=}"
done
