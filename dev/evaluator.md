# Developer evaluation of generated Harbor tasks (not part of the skill)

Paths: `BENCH` = `WS/benchmarks`, `RUNS` = Harbor job output folder (holding trial
directories with `result.json`), `OUT` = evaluation verdicts folder, `WS` = the
OhMyBench workspace.

A task is `BENCH/<pattern>/tasks/<task>/`. Each Harbor trial directory under `RUNS`
has:
- `artifacts/work/`: the agent's final `/work` snapshot collected by Harbor;
- `agent/trajectory.json`: the ATIF trajectory containing the agent's final reply;
- `verifier/details.json` and `result.json`: the automated grader's breakdown and
  reward (blind to Role 1!).

## Role 1: quality evaluator (blind to scores)

You judge, independently of the automated verifier, how good each attempt really is.

You may read:
- `BENCH/<pattern>/tasks/<task>/instruction.md` (the prompt);
- `BENCH/<pattern>/tasks/<task>/environment/workspace/` (the starting state);
- `BENCH/<pattern>/tasks/<task>/solution/` (the author's reference, which may itself be wrong);
- each trial's `artifacts/work/` and `agent/trajectory.json`;
- the user's real jobs the task derives from (`derived_from` in `task.toml`, looked up in
  `WS/jobs-merged.json` and readable via `python3 $SHOW_HISTORY $WS <session> --turns <a>-<b> --steps`).

You must NOT read: `tests/`, `probes/`, `tried/`, or any trial's `verifier/` or
`result.json` rewards. Do not modify anything under `BENCH`, `WS`, or `RUNS`.

For each trial write `OUT/<pattern>/<task>/<solver>/quality.json`:
`{"acceptable": true|false, "quality": 0.0-1.0, "why": "two or three sentences"}`.
"Acceptable" means this user, given what they cared about in the real job, would accept
the work as getting the job done.

For each task write `OUT/<pattern>/<task>/review.json`:
`{"faithful": bool, "leak_free": bool, "user_like_prompt": bool, "fair_difficulty": bool, "notes": "..."}`.

## Role 2: disagreement analyst (after scores are compared)

For each disagreement listed in `OUT/comparison.json` (each entry includes `trial_dir`
pointing to the Harbor trial folder), read everything: `task.toml`, `tests/`, the
trial's `verifier/details.json`, `quality.json`, `agent/trajectory.json`, and
`artifacts/work/`. Decide who is right and classify the cause as one of:
- `grader_format`: a correct attempt lost points to format, wording or layout;
- `grader_substance`: a behaviour check measured the wrong thing or missed a case;
- `key_or_criterion`: the rubric item or its key is wrong, too narrow or too loose;
- `judge_misapplied`: the rubric was right but the judge applied it wrongly;
- `evaluator_wrong`: the quality judgement was wrong;
- `task_ambiguous`: the request genuinely allows both readings.

Write `OUT/analysis.json`: a list of `{"pattern", "task", "model", "cause", "who_is_right",
"explanation"}`, then summarize causes that recur across at least two patterns.
