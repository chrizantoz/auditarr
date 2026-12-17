#!/bin/bash
# Print the kinds listed in NEW_KINDS (or the file given) on one line, space-separated: the value CI bakes into the image label
# io.github.chrizantoz.new-kinds. Comments (#) and blank lines are skipped. Exit 1 on anything that is not a CODE_LIKE_THIS,
# so a typo fails the build instead of quietly declaring nothing.
f="${1:-$(dirname "$0")/../NEW_KINDS}"
[ -f "$f" ] || exit 0
kinds=$(sed 's/#.*//' "$f" | tr ',\t\r' '   ' | tr -s ' ' '\n' | sed '/^$/d')
bad=$(printf '%s\n' "$kinds" | grep -v -E '^[A-Z][A-Z0-9_]*$' | sed '/^$/d')
[ -z "$bad" ] || { echo "NEW_KINDS: not a kind code: $(echo $bad)" >&2; exit 1; }
printf '%s\n' "$kinds" | sed '/^$/d' | sort -u | paste -sd' ' -
