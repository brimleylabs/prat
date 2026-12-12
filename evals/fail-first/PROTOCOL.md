# Fail first: the pre-registered benchmark

Written and committed before any counted run. Results go in a later commit (RESULTS.md,
results/) without changing this file.

## Question

When a card reports a bug, does PRAT hand over correct work more often if the builder must
show a test that fails on the code from before its fix (setting `fail_first = "bugs"`,
prat.engine.repro), and at what cost in time and money?

Source of the idea: reproduce-before-fix ("fail-to-pass") checks in the coding-agent
literature (UTBoost; "Beyond fail-to-pass"; SWE-bench verification practice). Untested on PRAT.

## Cases

The six "gnarly" cases of the Rich mutants benchmark (`evals/rich-mutants/cases/gnarly`,
ADDENDUM-4.md): three planted bugs per ticket, written from their symptoms. Hidden check: Rich's
whole suite with every catching test put back; it passes only if all three bugs are fixed and
nothing else broke. These cases were built and verified before this question was asked and have
never been run. The one-bug cases are not used: every setup already fixed 50-51 of 51 there.

## Conditions

PRAT at commit f6e0cfa, this installation's settings (sandbox off, race_builders 2, finish
checks on, rejections "second", Claude builder and reviewer), differing only in:

- **off**: `PRAT_FAIL_FIRST=off` (the release behaviour).
- **on**: `PRAT_FAIL_FIRST=bugs`.

All six cards read as bug reports, so "on" applies the instruction and the check to each.

## Runs

`prat eval run evals/rich-mutants/cases/gnarly --runtime claude --jobs 3 --label ff-<cond>-r<N>`,
up to 3 runs per card (the cases' own setting). Three rounds; each round runs both conditions,
one evaluation at a time, "off" first in rounds 1 and 3 and "on" first in round 2. 36 card runs
in all (6 cases x 2 conditions x 3 rounds). A run lost to an infrastructure fault (API outage,
clone failure) is listed with its reason and replaced once; a run PRAT itself fails is counted.

A smoke run (label ff-smoke) before this protocol only checked that the check fires with a real
model. It is not counted.

## Measures

- **Primary:** runs whose handed-over work passes the hidden check, out of 18 per condition.
- **Secondary:** bad work handed over (handed over, hidden check fails); first-attempt passes;
  runs per card; wall-clock time per card; model cost per card; for "on", how often the check
  found tests that passed on the old code or no tests at all (journal kind `verify.repro`).

Report every run; per condition the pass count, and for time and cost the median, fastest and
slowest. `evals/rich-mutants/tools/analyze.py` with prefix `ff-` makes the tables.

## Decision rule

Turn fail first on by default for bug cards only if all three hold:

1. "on" passes the hidden check at least 2 more times out of 18 than "off", or the same number
   with at least 2 fewer bad hand-overs;
2. "on" hands over no more bad work than "off";
3. "on" costs at most 25% more per card (median).

Otherwise it stays off. Overlapping time and cost ranges are reported as "no clear difference".

## What this does not show

How it does on real projects and other languages, or on cards whose bug the tests cannot reach
(interface, data or deploy faults). The bug-report test is a word match on the card's title and
goal. Three rounds are a small sample: a difference of one run is noise.
