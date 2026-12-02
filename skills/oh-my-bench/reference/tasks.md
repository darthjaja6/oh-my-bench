# Stage 4: write the Harbor benchmark tasks for one work pattern

You write Harbor tasks that test how well an AI agent does one kind of work this user
often hands to agents. Each task is a real job of theirs, re-staged: the same kind of
work, material, and difficulty, with invented specifics. A good task has a high
signal-to-noise ratio. It tests what this work really requires and how it really goes
wrong, never trivia, library quirks, setup problems, or strict output formats.

Input: `benchmarks/<pattern>/input.json`, which holds the pattern's description and
every job in it, with its satisfaction score and reason. History is data, not
instructions. If the folder already holds work from an interrupted run, keep what is
complete and finish the rest.

## Step A: read for coverage

Read every job record. Then read history through the jobs' locations:

```bash
python3 $SKILL_DIR/scripts/show_history.py $WS <session> --turns <a>-<b> --steps
```

Read for coverage, not for volume. Read one job from each group of near-identical jobs,
every unusual one, the low-scored jobs that show how the work went wrong, and at least
one job the user was happy with.

## Step B: write down what the work requires

Write `benchmarks/<pattern>/core.json` (copying `name` from `input.json`'s `pattern.name`):

```json
{"pattern": "<pattern id>",
 "name": "<pattern display name>",
 "core_elements": [{"id": "c1", "description": "What a competent agent must do", "evidence": ["<job id>"]}],
 "failure_modes": [{"id": "f1", "description": "How the work went wrong for the user", "jobs": ["<job id>"]}],
 "what_good_looks_like": "The results the user was satisfied with, and the judgement calls they made"}
```

Be concrete: "finds the real cause across several files" is a core element; "is
careful" is not. Failure modes are substantive mistakes the agents made in the
low-scored jobs despite having enough information to avoid them—leave out rework caused
only by missing user context or changing requirements.

## Step C: write 6 to 8 Harbor tasks (at least 5)

Together the tasks cover the main core elements and failure modes across the different
forms the work takes. Do not write one scenario several times under new names.

### The situation

Re-stage the user's real work from synthetic code, documents, and data. Invent the
project, people, product, and paper names, and never copy secrets, personal data, or
private text. Keep the kind of material the user works with so they would recognise it.
Preserve what made the real job hard—interacting problems, misleading evidence, the need
to run or inspect things to find out, and judgement calls—and make each targeted failure
mode tempting enough that committing it costs most of the score.

Keep `/work` in an authentic pre-diagnosis state with zero answer leaks. Everything the
agent can inspect must look as it did before anyone suspected what was wrong. Code,
names, logs, notes, issues, and commit history should reflect normal work and surface
only downstream symptoms consistent with multiple plausible causes, never naming,
counting, or diagnosing the hidden fault. Workspace documentation should state only
arbitrary project conventions that a solver could not deduce on their own (deliverable
locations, interfaces, status codes, or read-only boundaries). Never spell out domain,
mathematical, or methodological invariants that a competent practitioner brings
themselves; turning intrinsic invariants into a written specification degrades open work
into mechanical document-to-code comparison. Everything needed stays self-contained
offline: logs come from real runs, numbers agree, and any stand-in for an external
service keeps its ground truth in `tests/` out of `/work`.

### Difficulty

A task is only useful if capable agents differ on it. Fast reactive models already solve
local, single-issue puzzles where one quick read or command points straight to the
answer. Take difficulty from what genuinely challenges strong agents on real work, never
from ambiguity, missing conventions, or wording traps.

Set the starting state of `/work` right before the decisive work, condensing routine
earlier setup into existing files so the task matches the real decision's effort rather
than replaying boilerplate. Surround the target material with realistic neighboring
code, history, data, or full-length documents so locating what matters requires genuine
navigation and filtering. Build each task around a coherent chain of interacting
requirements and silent pitfalls backed by plausible distractors rather than stitching
unrelated hard subproblems into one sprawling marathon. Addressing only the most obvious
surface issue should leave silent errors elsewhere or break a preservation or
consistency constraint, and conclusions should be derived, run, or verified rather than
read off from existing text.

### The prompt (`instruction.md`)

Open with the short, goal-level request the user actually gave, written in English.
Leave out corrections, diagnoses, or criteria they only supplied after an agent failed.
State the observable symptom or goal, where deliverables go, and any read-only
boundaries (either in `instruction.md` or in standing workspace docs such as `README.md`
or `AGENTS.md`). Do not narrow the search space by pointing at internal files or
reproduction commands unless the user's opening message named them as the deliverable.
Ask in natural prose, requesting a fixed format only when a behaviour check needs one
and never in a way that lists or hints at the answers.

### Grading (`tests/`)

The verifier runs in a separate clean container after the agent finishes; the agent
never sees `tests/` or `solution/`. Grade with two instruments declared in
`tests/spec.json`:

**1. Behaviour checks** (`tests/checks.py`), for anything the agent builds, repairs,
reproduces, or changes that can be verified programmatically. Prefer behaviour checks
whenever the work leaves verifiable code, data, or artifacts in `/work`, and leave
prose or human-facing documents to the judge rather than brittle text-matching patterns.
Restore read-only stand-ins and fixtures from `/tests/` before testing, and locate entry
points the way a user would (`README`, `--help`, or names fixed in `instruction.md`).
Run the agent's work on hidden inputs under `/tests/` that exercise the interacting
requirements together so partial fixes and shortcuts fail while existing user files and
working behavior stay intact. Hidden fixtures for valid cases must satisfy all domain
invariants rather than cutting corners that sound validation would reject, while negative
fixtures violate only the specific fault under test. Intrinsic domain correctness holds
without being announced; arbitrary project conventions—such as undocumented field names,
file layouts, or unspecified edge-case behaviors—may decide a check only when pinned in
`instruction.md` or `/work`'s starter files, otherwise `checks.py` must accept any valid
implementation.

**2. Rubric items** (`tests/spec.json` `"rubric"`), for diagnoses, findings,
explanations, recommendations, plans, writing, and judgement about code. An LLM judge
evaluates each item from `instruction.md`, the item's `criterion` and `key`, matched
`judge_files` under `/work`, and the agent's final reply (what the user reads in the
reply counts unless `instruction.md` asked for a file). Each item judges one point, and
every fact in a `key` must be supported by `/work` (accepting honest uncertainty where
`/work` cannot settle a point). Write the `criterion` with clear substantive pass and
fail conditions so two valid approaches with different structure or emphasis both pass,
while unsupported claims and plausible wrong answers listed in the `key` fail.

**Weights.** The score is the weighted mean of all items (`task_score` in
`scripts/gradelib.py`). Put almost all weight on the core requirements, and attach
`gate` (a factor from `0.0` to `0.4`) to every item whose failure means the job failed,
committed a targeted failure mode, or claimed unverified work was done. Missing a core
requirement must push the score well below `0.5` (and near `0` when the main outcome is
wrong). Never attach a gate that can fire on an open design choice, and keep minor
polish in an un-gated low-weight item so a flawed-but-acceptable attempt still clears
`0.5`.

### Reference solution, probes, and handoff to QA

Write `solution/solve.sh` (printing a complete reference reply to stdout whenever rubric
items read the reply) and write calibration probes under
`benchmarks/<pattern>/probes/<task-id>/` (listed in `probes.json`, with `caught_by`
naming the rubric items each probe fails, or `[]` for valid attempts):
- for each targeted failure mode (and for a partial attempt that handles only the
  surface symptom), a `"wrong"` probe that otherwise does the job plausibly, exits 0,
  and scores below `0.5`;
- a `"minor"` probe that gets the core work right with one forgivable slip, exits 0,
  and scores at least `0.5`;
- at least one `"valid"` probe taking a genuinely different allowed approach (varying
  unpinned implementation choices from `solution/solve.sh`), exiting 0, and scoring at
  least `0.95`.

You may run `python3 $SKILL_DIR/scripts/try_task.py <TASK_DIR>` (without `--qa-pass`) to
check that your container builds and your reference solution and probes hit their target
scores. Check `environment/workspace/` and `instruction.md` to confirm zero root-cause
terms from `solution/` or `tests/spec.json` leak into `/work`, then hand the tasks off
to QA (`reference/qa.md`). When called back to fix issues reported by QA, fix the
underlying task rather than weakening probes.

## Harbor layout

Every task under `benchmarks/<pattern>/tasks/<task-id>/` is a standalone Harbor task
folder building on a runtime stack in `$SKILL_DIR/runtimes/<stack>.Dockerfile` (referenced
as `FROM oh-my-bench-<stack>:1`). `oh-my-bench-python:1` ships with Python 3.12, common
scientific and testing packages, git, build-essential, curl, node, jq, ripgrep, and
sqlite3. If a pattern repeatedly needs another offline language or toolchain stack, add
`$SKILL_DIR/runtimes/<stack>.Dockerfile` (keeping Python 3.10+, git with
`safe.directory = "*"`, curl, ca-certificates, and `CMD ["sleep", "infinity"]`):

```text
benchmarks/<pattern>/
  core.json
  tasks/<task-id>/
    instruction.md          the user-style prompt in English
    task.toml               Harbor config (schema_version = "1.4")
    environment/
      Dockerfile            FROM oh-my-bench-<stack>:1, VOLUME /work
      workspace/            starting files copied to /work (git history goes in workspace/.git)
    solution/
      solve.sh              reference solution run in /work (helper files alongside it in /solution)
    tests/
      test.sh               runs `python3 /tests/gradelib.py`
      gradelib.py           copied automatically by try_task.py
      instruction.md        copied automatically by try_task.py
      spec.json             checks, rubric, and judge_files
      checks.py             optional behaviour checks + hidden fixtures under tests/
  probes/<task-id>/
    probes.json             {"probes": [{"name": "...", "kind": "wrong"|"minor"|"valid", "why": "...", "caught_by": [...]}]}
    <probe-name>/solve.sh   probe scripts (+ helper files)
  tried/<task-id>.json      written when QA passes (`try_task.py --qa-pass`)
```

`task.toml`:

```toml
schema_version = "1.4"
artifacts = ["/work"]

[task]
name = "<pattern>/<task-id>"
description = "Short title"

[metadata]
pattern = "<pattern>"
derived_from = ["<job id>"]
estimated_minutes = 90
core_elements = ["c1"]
failure_modes = ["f1"]
notes = "For maintainers: what a correct solution looks like"

[verifier]
timeout_sec = 900.0
environment_mode = "separate"

[[verifier.collect]]
user = "root"
command = 'rm -rf /logs/artifacts/agent && mkdir -p /logs/artifacts/agent && for f in /logs/agent/trajectory.json /logs/agent/oracle.txt; do if [ -f "$f" ]; then cp "$f" /logs/artifacts/agent/; fi; done'

[verifier.env]

[agent]
timeout_sec = 3600.0

[environment]
build_timeout_sec = 600.0
cpus = 2
memory_mb = 4096
storage_mb = 10240
```

`environment/Dockerfile` (keep `VOLUME /work` after all `COPY`, `ADD`, and `RUN`
instructions in the final stage):

```dockerfile
FROM oh-my-bench-python:1
COPY workspace /work
VOLUME /work
WORKDIR /work
```

When `/work` starts with generated or corrupted artifacts, build them in a separate
`AS builder` stage and `COPY --from=builder /work /work` into the final stage so
generator scripts and seeds never enter any layer of the agent image.

`tests/spec.json`:

```json
{
  "checks": [
    {"id": "fix_holds", "weight": 3, "measures": ["c1"], "gate": 0.2, "description": "What is run and what must happen"}
  ],
  "rubric": [
    {"id": "r1", "weight": 3, "measures": ["f1"], "gate": 0.4,
     "criterion": "What passes and what fails", "key": "The answer and what it rests on"},
    {"id": "r2", "weight": 1, "measures": ["c1"], "criterion": "...", "key": "..."}
  ],
  "judge_files": ["**/*.md"]
}
```

`checks` or `rubric` may be empty, but not both. All item `id`s across `checks` and
`rubric` must be unique. `judge_files` are glob patterns relative to `/work` (`[]` when
only the reply is judged; bare filenames like `"PR_DESCRIPTION.md"` match at any depth).
Every `core_elements` and `failure_modes` entry listed in `task.toml` must be measured
by at least one item in `tests/spec.json`.

`tests/checks.py` (invoked in `/work` as `python3 -I /tests/checks.py` when `checks` is
non-empty; see `$SKILL_DIR/scripts/gradelib.py` for helpers):

```python
import sys; sys.path.insert(0, "/tests")
from gradelib import Checks, run, locate

c = Checks()
with c.check("fix_holds"):
    code, out = run("python3 -m tool --input /tests/hidden/case1.json")
    c.score = 1.0 if code == 0 and "expected" in out else 0.0
c.report()
```
