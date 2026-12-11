# Speed benchmark: protocol

Written on 2026-12-11, before any of the runs it describes. The results will be in
`RESULTS.md` and every run's record under `results/`, added in a later commit without changing
this file.

## Question

Does the candidate commit `c546446` build a feature faster than the released commit `50c8450`,
without passing the hidden check less often or costing more? The candidate's changes since the
release:

1. The reviewer, the security reviewer and the held-out test writer get structured output (a JSON
   schema) instead of a JSON block fished out of prose.
2. The setup playbook keeps one rule for a runtime missing in the sandbox instead of two.
3. The builder is no longer told to state a plan before its first edit; the planner is given the
   plan's purpose instead of a 12-step cap.
4. When PRAT runs the gates as the builder finishes, the builder is told so: it runs the tests
   for the code it changed while it works and runs setup once, instead of being told to run the
   project's whole test command before finishing.

Change 4 is the one expected to save time. It comes from two weeks of real cards on PRAT Cloud
(33 runs): a builder's own test runs took 53 s each on average, 19% of build time, and setup
re-runs up to 3 minutes each.

## Cases

The three cases of [feature-bench](../feature-bench/PROTOCOL.md), unchanged:
giftcards (evals/swarm/giftcards), megastore (evals/swarm-xl/megastore) and coverage
(evals/packbench/coverage-stale-files).

## Conditions

| Name | What runs |
| --- | --- |
| `released` | PRAT at `50c8450`, the card as one card (feature-bench's `single`). |
| `candidate` | PRAT at `c546446`, the same. |

Both use the same runner (`evals/feature-bench/run.py`, identical in both commits), PRAT's
defaults with nothing tuned, the same Claude login and the same machine (macOS, Apple M5 Pro).

## Runs

- Five runs of each condition on each case: 30 runs.
- One run at a time, in rounds: every case and condition once, then again, so that a slow hour
  does not land on one condition. Within a round the order is giftcards, megastore, coverage,
  `released` before `candidate`.
- A run is limited to 25 minutes.

## What is measured

Primary, as in feature-bench:

- **Seconds**: wall-clock time from starting the card to a result in review.
- **Hidden check**: passed or failed, on the commit the run produced.
- **Outcome**: the card's final status. A run that fails, times out or errors is a failed run.
- **Model cost in US dollars**, as the runtime reports it.

Secondary, chosen now and reported as an explanation, not a finding: from each run's journal,
the number and total seconds of the builder's shell commands that run the project's test or
setup command.

## Reporting rules

- Every run is reported. None is dropped or repeated to replace a bad one. A run lost to
  something outside the test (a rate-limit refusal, a power cut) is listed as lost with the
  reason, and one replacement is run.
- For each case and condition: the median, fastest and slowest time, the median cost, and how
  many of the five passed the hidden check. Times of failed runs are shown but not counted in the
  median.
- No significance is claimed from five runs. The ranges are the result: where they overlap, the
  result is "no clear difference".

## Decision rule (written before the runs)

The candidate replaces the release only if, on every case, it passes the hidden check at least
as often and its median cost is no more than 10% higher. It is called faster only where its
median time is lower and the ranges do not overlap; otherwise its time is reported as no clear
difference, and it is kept for its other changes only if it is no slower.

## What this does not show

The cases' test suites are fast (seconds to half a minute), so change 4's saving on projects
whose suites take minutes (as on PRAT Cloud) is not measured here; it is followed afterwards on
real cards with the same journal measure as above.
