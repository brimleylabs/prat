#!/bin/bash
# bench.sh <work root> <released src> [rounds]: the runs PROTOCOL.md describes, one at a time.
# <released src> is the src/ folder of a checkout of the released commit. Run from the repository
# root (the candidate) with PRAT's virtual environment python in PY. Records land in
# evals/speed-bench/results/<case>-<condition>-<round>.json.
set -u
WORK=$1; RELEASED_SRC=$2; ROUNDS=${3:-5}
PY=${PY:-python}
LIMIT=$(command -v timeout || command -v gtimeout || true); [ -n "$LIMIT" ] && LIMIT="$LIMIT 1500"
OUT=evals/speed-bench/results
mkdir -p "$OUT" "$WORK"

one() { # one <case> <dir> <condition> <round>
  local name=$1 dir=$2 condition=$3 round=$4 label=$1-$3-$4 path=""
  [ -f "$OUT/$label.json" ] && { echo "have $label"; return; }
  [ "$condition" = "released" ] && path=$RELEASED_SRC
  echo "$(date +%H:%M:%S) start $label"
  PYTHONPATH=$path $LIMIT "$PY" evals/feature-bench/run.py "$dir" single "$WORK/$label" > "$WORK/$label.log" 2>&1
  local status=$?
  if [ -f "$WORK/$label/result.json" ]; then cp "$WORK/$label/result.json" "$OUT/$label.json"
  else printf '{"mode": "single", "final_status": "no result (exit %s)", "seconds": null, "hidden_check": {"passed": false}}\n' "$status" > "$OUT/$label.json"; fi
  echo "$(date +%H:%M:%S) done  $label: $(grep -o '"seconds": [0-9.a-z]*' "$OUT/$label.json" | head -1) $(grep -o '"passed": [a-z]*' "$OUT/$label.json" | head -1)"
}

for round in $(seq 1 "$ROUNDS"); do
  for case in giftcards megastore coverage; do
    case $case in
      giftcards) d=evals/swarm/giftcards ;;
      megastore) d=evals/swarm-xl/megastore ;;
      coverage)  d=evals/packbench/coverage-stale-files ;;
    esac
    for c in released candidate; do one $case $d $c $round; done
  done
done
echo "BENCH-DONE"
