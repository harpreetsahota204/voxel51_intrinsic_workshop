#!/usr/bin/env bash
# Downloads the table textures render_part.py uses: 16 surfaces from
# ambientCG (https://ambientcg.com, CC0, free for any use), about 340 MB.
#
#   ./download_textures.sh [folder]    # default: downloads/textures
#
# The list is surfaces a part could sit on in a workcell: wood, chipboard,
# bare and painted metal, concrete, plastic, rubber and fabric.
# BlenderProc's own `blenderproc download cc_textures` fetches all ~2,000
# ambientCG materials (tens of GB); this is the small subset we need.
# Rerunning skips textures already downloaded.
set -euo pipefail

TEXTURES=(
  Wood049 WoodFloor051 Chipboard004 Chipboard007
  Metal032 Metal046B Metal055A PaintedMetal012
  PaintedMetal009 PaintedMetal016 Concrete034 Concrete046
  Plastic006 Plastic010 Rubber004 Fabric061
)
OUT="${1:-downloads/textures}"

for id in "${TEXTURES[@]}"; do
  dir="$OUT/$id"
  # BlenderProc's loader looks for <id>_2K-JPG_Color.jpg in each folder.
  if [[ -f "$dir/${id}_2K-JPG_Color.jpg" ]]; then
    continue
  fi
  echo "Downloading $id"
  mkdir -p "$dir"
  # ambientCG refuses requests without a browser-like User-Agent.
  curl -fsSL -A "Mozilla/5.0" -o "$dir/$id.zip" \
    "https://ambientcg.com/get?file=${id}_2K-JPG.zip"
  unzip -qo "$dir/$id.zip" -d "$dir"
  rm "$dir/$id.zip"
done
echo "Textures in $OUT/"
