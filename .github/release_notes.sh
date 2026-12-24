#!/usr/bin/env bash
# Prints the CHANGELOG.md section of one version: release_notes.sh 1.0.3. Fails when there is none
set -euo pipefail
notes=$(tr -d '\r' < CHANGELOG.md | awk -v v="$1" '/^## /{on=($2==v); next} on' | sed '/./,$!d')
[ -n "$notes" ] || { echo "CHANGELOG.md has no section '## $1'" >&2; exit 1; }
printf '%s\n' "$notes"
