#!/bin/bash
# bench.sh: the runs PROTOCOL.md describes, one evaluation at a time. Run from the repository
# root with PRAT's virtual environment. Each evaluation's id is logged; the analysis reads
# $PRAT_HOME/evals by label prefix "ff-".
set -u
PRAT=${PRAT:-.venv/bin/prat}
one() { # one <cond> <round>
  local cond=$1 round=$2 label=ff-$1-r$2 mode=off
  [ "$cond" = on ] && mode=bugs
  if ls "${PRAT_HOME:-$HOME/.prat}/evals" | grep -q -- "-$label\$"; then echo "have $label"; return; fi
  echo "$(date +%H:%M:%S) start $label"
  PRAT_FAIL_FIRST=$mode "$PRAT" eval run evals/rich-mutants/cases/gnarly --runtime claude --jobs 3 --label "$label"
  echo "$(date +%H:%M:%S) done  $label"
}
one off 1; one on 1
one on 2;  one off 2
one off 3; one on 3
echo "BENCH-DONE"
