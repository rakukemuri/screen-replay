#!/usr/bin/env bash
# Prints the notes of one version: release_notes.sh 1.0.3. English from CHANGELOG.md as is, Russian from
# CHANGELOG.ru.md folded under a spoiler. Fails when either file has no section for the version
set -euo pipefail
section() {
  local notes
  notes=$(tr -d '\r' < "$1" | awk -v v="$2" '/^## /{on=($2==v); next} on' | sed '/./,$!d')
  [ -n "$notes" ] || { echo "$1 has no section '## $2'" >&2; return 1; }
  printf '%s\n' "$notes"
}
en=$(section CHANGELOG.md "$1")
ru=$(section CHANGELOG.ru.md "$1")
# updates.note_lines() reads this layout
printf '%s\n\n<details><summary>Русский</summary>\n\n%s\n\n</details>\n' "$en" "$ru"
