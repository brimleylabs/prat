# Speed benchmark: results

Runs made on 2026-12-11 on macOS (Apple M5 Pro) under [PROTOCOL.md](PROTOCOL.md), written and
committed (82ce640) before the first run. Released `50c8450` against candidate `c546446`, both as
one card, through `evals/feature-bench/run.py`. 30 runs, plus one replacement. Every run's
record is under [results/](results/); `report.py` prints the table from them.

## Results

| Case | Condition | Median s | Fastest | Slowest | Passed | Median cost |
|---|---|---|---|---|---|---|
| giftcards | released | 53 | 50 | 67 | 5 of 5 | $0.26 |
| giftcards | candidate | 59 | 48 | 62 | 5 of 5 | $0.40 |
| megastore | released | 170 | 150 | 234 | 5 of 5 | $1.14 |
| megastore | candidate | 132 | 122 | 164 | 5 of 5 | $0.99 |
| coverage | released | 233 | 180 | 332 | 5 of 5 | $1.73 |
| coverage | candidate | 188 | 152 | 306 | 5 of 5 | $1.20 |

- Every run passed its hidden check: 15 of 15 for each condition.
- **Lost run:** `coverage-released-1` was lost before its card started (cloning coverage.py from
  GitHub failed: `fetch-pack: invalid index-pack output`). It is kept as
  `results/coverage-released-1.lost.json`, and one replacement ran after the 30, as the protocol
  says.

## Against the decision rule

- **Hidden check at least as often on every case:** yes (5 of 5 everywhere).
- **Median cost no more than 10% higher on every case:** **no.** On giftcards the candidate's
  median was $0.40 against $0.26 (+54%). It was lower on megastore ($0.99 against $1.14) and
  coverage ($1.20 against $1.73).
- **Faster:** nowhere, by the protocol's test. The medians are lower on megastore (132 s against
  170 s) and coverage (188 s against 233 s), but the ranges overlap on both (122 to 164 against
  150 to 234; 152 to 306 against 180 to 332). Giftcards is level (59 s against 53 s, overlapping).

**Under the rule written before the runs, the candidate does not replace the release.**

## Explanation, not a finding

These were chosen after the results were known.

- **Giftcards cost has two clusters in both conditions:** runs cost about $0.20 to $0.26 or about
  $0.31 to $0.43. The release landed in the low cluster 3 times in 5, the candidate once. With
  PRAT racing two builders, that may be how long the losing builder ran rather than a change in
  behaviour. Five runs cannot tell.
- **Unreadable reviews in real use:** on PRAT Cloud over the last 30 days, 1 of 29 real
  reviews could not be read by the released reviewer. The candidate's structured output removes
  that failure; its reviewer verdicts were read in every run here. That is a reliability fix,
  not a speed result.
