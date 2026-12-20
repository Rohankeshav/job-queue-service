# M8 walkthrough: portfolio README and interview prep

**What M8 delivers:** a README that leads with the measured results, walkthroughs for every
milestone, and `docs/INTERVIEW_PREP.md` with resume bullets that use only those measurements.

## Files

- `README.md`: results, how to run the service, how claiming and completion work, and the
  limits of the measurements.
- `docs/WALKTHROUGH_M1.md` through `docs/WALKTHROUGH_M7.md`: the files, choices, and interview
  questions for each milestone. M3 through M7 are expanded here so each one names every file
  from that milestone.
- `docs/WALKTHROUGH_M8.md`: this file.
- `docs/INTERVIEW_PREP.md`: resume bullets, a short spoken summary, and the limitations to
  state before they are asked.
- `docs/results/m6-fault-injection.json` and `docs/results/m7-load-test.json`: the raw counts
  the README quotes.

## Design choices

**Quote the run, including the awkward parts.** The kill test completed every job once, and
one handler started twice. The load test's end-to-end latency is several seconds because one
worker fell behind eight submitters. Both facts are in the results table.

**Keep earlier walkthroughs.** M1 and M2 already explained each file. M8 does not rewrite
those. It fills in M3 through M7, which had been shorter summaries.

**No new measurement in M8.** The numbers are the M6 and M7 runs, plus a local test run on
this branch: 93 passed, coverage 88% (520 statements, 56 missed, branch coverage on).

## Interview questions

**Which number would you put on a resume?** The fault-test counts, because they show the
recovery path, and the load-test rates with the machine spec. Say that one handler started
twice, and that end-to-end latency includes queue wait.

**Why not claim exactly-once execution?** The recorded kill run started 13 handlers for 12
jobs. The completion row is what stayed unique.

**What is missing from the load test?** It used one worker, turned the rate limit off, and
ran the clients on the same VM as the service.
