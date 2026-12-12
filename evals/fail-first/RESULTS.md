# Fail first: results

Protocol: PROTOCOL.md (commit b5125bb), PRAT f6e0cfa. Runs 2026-12-11 20:30-20:44 CT, all 36
counted; no run lost (two "exit code -9" lines in the log are losing race builders being
stopped; every card handed over). Raw per-run data: results/analysis.json.

| Condition | Runs | Passes hidden check | Bad work handed over | Cost per card, median (range) | Time per card, median (range) |
| --- | --- | --- | --- | --- | --- |
| off | 18 | 17/18 | 1 | $0.41 ($0.26-0.46) | 46 s (31-82) |
| on | 18 | 16/18 | 2 | $0.36 ($0.23-0.55) | 48 s (35-90) |

| Case | off | on |
| --- | --- | --- |
| column-nul-kilobyte | 2/3 | 1/3 |
| grid-edge-split-ranges | 3/3 | 3/3 |
| highlight-tilde-ranges | 3/3 | 3/3 |
| pad-justify-export | 3/3 | 3/3 |
| row-linerange-recursion | 3/3 | 3/3 |
| slices-emoji-html | 3/3 | 3/3 |

The check (journal `verify.repro`) ran on all 18 "on" runs and every time found the builder's
tests already failing on the code from before the fix: it never sent work back.

## Decision

Rule 1 fails (on passes one fewer, not two more). Fail first stays off. Cost and time ranges
overlap: no clear difference.

## Explanation (chosen after the results, not a finding)

The builder already writes a reproducing test first: these cards ask for "a test that covers
each fix", and PRAT's finish checks run the tests. The check had nothing to catch. The misses
are all on one case (column-nul-kilobyte) in both conditions, where a builder fixed two of three
bugs; a test-first rule does not help a bug the builder never finds.

## Afterwards

The fail-first code (prat.engine.repro, setting fail_first) was removed in the next commit, since it showed no gain. It is kept in history at f6e0cfa if it is ever retried.
