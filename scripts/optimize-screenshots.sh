#!/usr/bin/env bash
# Shrink the raw README screenshots into docs/screenshots/.
#
# Usage: scripts/optimize-screenshots.sh [RAW_DIR]
#
# RAW_DIR (default /tmp/deadline-rescue-shots) holds the PNG files written by
# ui/e2e/capture-screenshots.spec.js. Each one is reduced to a 128-colour
# palette PNG with ffmpeg (the UI is flat colour and text, so nothing visible
# is lost) and written to docs/screenshots/ under the same name.
set -euo pipefail

raw="${1:-/tmp/deadline-rescue-shots}"
dest="$(cd "$(dirname "$0")/.." && pwd)/docs/screenshots"

shopt -s nullglob
files=("$raw"/*.png)
if [ "${#files[@]}" -eq 0 ]; then
  echo "No PNG files in $raw; run the capture spec first." >&2
  exit 1
fi

mkdir -p "$dest"
for file in "${files[@]}"; do
  ffmpeg -v error -y -i "$file" \
    -filter_complex "split[a][b];[a]palettegen=max_colors=128[p];[b][p]paletteuse=dither=none" \
    -frames:v 1 "$dest/$(basename "$file")"
  printf '%s  %s KB\n' "$(basename "$file")" "$(( $(stat -c %s "$dest/$(basename "$file")") / 1024 ))"
done
