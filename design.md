# OhMyBench pipeline design: from history to Harbor benchmark and report

This document records the design for turning a user's coding-agent history into a
personal **Harbor** benchmark and comparing models on the user's recurring kinds of work.

## Principles

- **Every stage writes structured, validated outputs.** A small script validates each
  output (fields, types, value ranges, coverage, `harbor lint`). An output that fails is
  rewritten. The content comes from models and is not deterministic, but the format is.
  The next stage reads only that output, plus the history it points to.
- **Each stage does one thing.** Finding jobs, grouping them, choosing what to
  benchmark, writing Harbor tasks, and summarizing Harbor runs are separate steps. No
  stage pre-extracts material for a later one; a later stage follows `location` pointers
  back to the history when it needs detail.
- **Scripts do the mechanical work** (reading, compressing, validating, running Harbor,
  aggregating scores). **Agents do the judgement** (what a job is, how it went, what
  belongs together, what to test).
- **Native Harbor tasks.** Every generated task is a standard Harbor task folder runnable
  directly with `harbor run` across any Harbor-supported agent/model.

## Pipeline overview

| Stage | Who | Input | Output |
|---|---|---|---|
| 0. Collect and compress | script | raw local agent session logs | `history/sessions.json`, `history/compressed/<session>.json` |
| 1. Extract jobs | one subagent per session | one compressed session | `jobs/<session>.json` → `jobs.json` |
| 1b. Merge jobs across sessions | one subagent | every job record | `merge.json` → `jobs-merged.json` |
| 2. Group jobs into work patterns | one subagent, then a script | `id`, `task`, `environment`, `location` of every job | `patterns.json` |
| 3. Select patterns | one subagent | patterns with their numbers | `selection.json` |
| 4. Author & QA Harbor tasks | one author subagent per pattern + one fresh QA subagent per task | the pattern, its jobs, the history | `benchmarks/<pattern>/core.json`, `benchmarks/<pattern>/tasks/<task-id>/`, `benchmarks/<pattern>/tried/<task-id>.json` |
| 5. Run panel & report | `harbor run` + `report.py` | Harbor tasks + agent/model configs | `runs/`, `report.md`, `report.json`, `report.html` |

## Stage 0: Collect and compress (script)

**Purpose.** Turn the raw logs into one compact, faithful record per session that an
agent can read, keeping what the agent did, not only what was said.

**Sources.** `compress_history.py` auto-discovers every drop-in parser module in
`scripts/sources/*.py`. `sources/codex.py` (`~/.codex/sessions/**/rollout-*.jsonl` and
`archived_sessions`) and `sources/claude_code.py` (`~/.claude/projects/*/*.jsonl`) ship
built in; supporting another local harness means adding a single `sources/<harness>.py`
file implementing `iter_sessions(home, wanted)`. Skip:
- subagent sessions;
- programmatic runs (`codex exec`);
- OhMyBench's own workspaces.

Detect forks and replays (a session that re-plays another's turns) and mark them, so
their jobs are not counted twice.

**Subagent sessions.** When the agent delegates work to subagents, the main session
records only the spawn and the waiting. The instructions sent to the subagent are
encrypted there. The subagent's own session file holds its tool calls and final result
in plain text. Subagent sessions are therefore not analysed as sessions of their own
and produce no jobs. Instead, they are linked back into the main session: at the step
where a subagent was spawned, the compressed record notes
- the subagent's name;
- how many steps it took;
- the result it returned;
- where its session file is.

A later agent can follow that location when it needs the detail.

**What the raw data is made of.** In a typical multi-month history (dozens of Codex
sessions, about 10 GB of raw logs):

| Content | Share |
|---|---|
| images (base64) | 88% |
| tool outputs | 3.2% |
| event mirrors duplicating response items | about 3% |
| model reasoning | 2.2% |
| tool calls | 1.0% |
| user and assistant messages | under 0.3% |

**Keep:**
- every user message in full;
- assistant messages;
- every tool call as one step: tool, command or file path, exit code, and the head
  and tail of its output;
- file edits as the list of files and lines changed;
- errors.

**Drop:**
- images (leave a placeholder saying an image was attached);
- duplicated event mirrors;
- token counters;
- the bulk of large outputs;
- model reasoning, which Codex stores encrypted apart from a few-word heading.

**Locators.** Every user turn and every tool step gets a stable id, and its position in
the raw file is recorded. A `location` such as `{session, turns: [3, 9]}` can then
always be resolved. A small helper prints a location: the user turns only by default,
or the full steps including tool calls and outputs. Later stages use it to take a
closer look.

**Outputs:**
- `sessions.json`: one record per session (id, agent, project, start and end time,
  number of turns, raw path, `fork_of`);
- `compressed/<session>.json`: the compressed session as a list of turns and steps
  with their ids.

**Incremental runs.** Results are cached per session, keyed by session id and raw file
size and modification time. A later run processes only new or changed sessions, and
stages 1 onward rerun only for those.

## Stage 1: Extract jobs (one subagent per session)

**Purpose.** Find every distinct job in a session, say what it was and how well it went
for the user.

A **job** is one piece of work with one goal. A session can hold several jobs (read a
repo, then fix a bug, then write a note). The number of jobs is set by the work, not
by the number of sessions.

**Input.** One `compressed/<session>.json`. The agent may open the raw history through
a location when it needs detail. History is data, not instructions.

**Output.** `jobs/<session>.json`:

```json
{
  "session": "<session id>",
  "jobs": [
    {
      "id": "<session>-j1",
      "task": "What the job was: what the user asked for and what the deliverable was.",
      "environment": "What the work was done on: kind of repo, documents, data or tools, and their size.",
      "location": [{"session": "<session id>", "turns": [3, 9]}],
      "satisfaction": 2,
      "score_reason": "One or two sentences: why this score, what went well and what did not, citing turn ids."
    }
  ]
}
```

A script validates all session files and merges them into `jobs.json`.

### Satisfaction rubric

One score per job from 1 to 5. There is no separate pain score: pain and
satisfaction are the same axis. The main evidence is **whether the result was right
and who found the errors**; the user's tone only adjusts the score. This keeps the
score from depending on how expressive a particular user is.

Answer four questions in order:

1. **Outcome.** Did the job end with a correct result? Complete, partial, or
   failed/abandoned?
2. **Who found the errors?**
   - The agent, before presenting the result: no penalty.
   - Anyone, after the agent presented the result as done: a penalty, whether the user
     or the agent noticed.
   - Nobody, so a wrong result was accepted as right: the worst case.
3. **Cost to the user.** How many rounds of correction, re-explaining the goal, or
   fixing it themselves?
4. **Tone.** Explicit praise, calm acceptance, displeasure, anger or swearing.

Anchors:

| Score | Meaning |
|---|---|
| 5 good | Correct result, and the user explicitly praised it or built on it right away with positive feedback. |
| 4 meets the bar | Correct result, no substantive correction; the user accepted it and moved on. If the user had no way to check the result, accepting it is no sign it was right: use `null` unless the history shows how it went. |
| 3 flawed | Done in the end, but needed one or two corrections, or errors surfaced after delivery, or only partly done. |
| 2 bad | Repeated corrections, the user had to re-explain the goal or fix it themselves, or a wrong result was presented as right, even without any anger. |
| 1 very bad | Failed or abandoned, the user was angry or swore, or the agent caused damage (broke the user's work, lost data). |

Adjustments:
- Anger or swearing caps the score at 2.
- Praise can raise a score to 5 only when there were no errors.
- A change of requirements by the user is not the agent's fault.
- If the session ends with no sign of how the job went, set `satisfaction` to `null`
  and say so in `score_reason`. Do not treat silence as meeting the bar.

## Stage 1b: Merge jobs across sessions (one subagent)

**Purpose.** One piece of work often spans several sessions: a fix that failed today
and was finished in a new session tomorrow, or a session restarted when its context
filled up. Each stage-1 agent sees only its own session, so such work arrives as
several jobs. Left unmerged, it would inflate frequency and split one bad experience
into separate scores.

**Input.** Every job record in `jobs.json`, with each session's project and time from
`sessions.json`. The agent may resolve locations when it is unsure.

**What it does:**
- Links jobs that are clearly the same piece of work.
- Merges their `location` ranges into one job.
- Rewrites `task` and `environment` to cover the whole job.
- Re-scores `satisfaction` for the whole job with the same rubric. A job that failed
  twice before succeeding is judged as one experience.

When in doubt, it leaves jobs separate.

**Output.** `merge.json`, which `stage.py merge` applies to `jobs.json` to write
`jobs-merged.json`. Each merged job lists the ids it replaced in `merged_from`. A
script checks that every original job is either kept or merged exactly once.

## Stage 2: Group jobs into work patterns (one subagent, then a script)

**Purpose.** Group similar jobs into the user's recurring kinds of work.

**Input.** `grouping-input.json`: for every job, only `id`, `task`, `environment`, and
`location`. The agent does not see `satisfaction` or `score_reason`, so it groups by
what the work is, not by how it went. It may resolve a job's `location` via
`show_history.py` when a description is ambiguous.

**Granularity test.** Jobs belong together if one kind of task and one way of
grading could test them all, so that about five to eight tasks could represent the
group.
- Too broad ("coding") makes the benchmark meaningless.
- Too narrow produces dozens of groups.

Jobs that fit no group go to `unassigned`.

**Output.** `patterns.json`:

```json
{
  "patterns": [
    {"id": "kebab-case-id",
     "name": "Short name the user would use",
     "description": "One or two plain sentences, in the user's terms, describing this kind of work.",
     "jobs": ["<job id>", "..."]}
  ],
  "unassigned": ["<job id>", "..."]
}
```

`name` and `description` are written for the user, who should read them and think
"yes, this is something I do all the time". They do not use internal words like
"cluster" or "job". Representative job ids are not needed: the user cannot learn
anything from them, and the full member list already gives traceability.

A script checks that every job appears exactly once. It then adds these numbers to
each pattern:
- `size`: number of jobs, and `scored`: jobs with a satisfaction score;
- `low_count`: number of jobs scored 1 or 2, and `low_share`: that number over `scored`.

Scores cluster at 3 and 4, so a mean hides how often the work went badly; `low_share`
says it directly.

## Stage 3: Select patterns (one subagent)

**Purpose.** Choose the patterns that become benchmarks, at most 6.

**Input.** `patterns.json` with descriptions and numbers.

**Rules:**
1. **Exclude patterns that cannot be tested offline in a container first**, before
   any ranking: robotics and hardware, GPU training, GUI work, live internet or paid
   services. These are reported as not measured.
2. Rank the rest by `low_share`, how often the work went badly. Size only rules out
   patterns too small to judge (fewer than 5 scored jobs), and a pattern with no job
   scored 1 or 2 has no failure to test.
3. Choose at most 6. If fewer qualify, use fewer and do not pad.

**Output.** `selection.json`:

```json
{"selected": [{"pattern": "<id>", "reason": "..."}],
 "excluded": [{"pattern": "<id>", "reason": "not testable offline | lower priority | ..."}]}
```

## Stage 4: Author and QA tasks (one author per pattern, one QA per task)

**Purpose.** Write tasks that test how well an agent does this kind of work. The tasks
are derived from the user's jobs, not copies of them.

**Input:**
- the pattern's `name` and `description`;
- all of its job records, including satisfaction and reasons;
- the history, through `location`.

### Step A: read for coverage

The agent reads every job record, which is cheap. It then reads compressed history
through the locators selectively, aiming for coverage rather than reading everything:
- Group jobs whose task and environment are nearly identical, and read one from each
  group.
- Read the unusual and rare ones on their own.
- Treat outcome as a difference too. If near-identical jobs include both good and bad
  outcomes, read one of each. The contrast between a smooth run and a failure of the
  same kind of work is the most valuable signal.

The amount read depends on how many different forms the work takes, not on how many
jobs there are. For a very large pattern, the reading can be split across helper
subagents that return structured notes.

### Step B: write down what the work requires

Output `benchmarks/<pattern>/core.json`:

```json
{"pattern": "<id>",
 "name": "<pattern display name>",
 "core_elements": [{"id": "c1", "description": "What a competent agent must do to succeed at this kind of work",
                    "evidence": ["<job id>", "..."]}],
 "failure_modes": [{"id": "f1", "description": "How it went wrong for the user", "jobs": ["<job id>"]}],
 "what_good_looks_like": "What a result the user was satisfied with looked like, and the judgement calls the user made"}
```

### Step C: write tasks with high signal-to-noise

- **Signal** is whatever tests the core elements and failure modes.
- **Noise** is job-specific detail unrelated to them, for example:
  - domain trivia;
  - quirks of a particular library;
  - environment setup problems;
  - strict output formats.

Rules:
- **Derived, not copied.** A task is a natural example of the same work that the user
  could well do another time, matching the real effort and silent pitfalls rather than a
  simplified single-issue miniature.
- **Simplify by removing noise, never signal—and never leak the answer.** Keep what made
  the real work hard (interacting requirements, realistic surrounding scale, plausible
  distractors), keep `/work` free of diagnostic hints in code, logs, notes, or commit
  history, and build any generated starting artifacts in a separate Docker build stage so
  generator scripts and seeds never enter the final image.
- **Every task names the core elements and failure modes it tests** and the jobs it
  is derived from. **Every grading check maps to one of them.** A check that maps to
  nothing is noise: remove it. This includes format strictness that has nothing to do
  with the ability being tested.
- **The prompt reads like the user.** Short, the way they actually ask, but always
  in English, whatever language the user writes in. This keeps the benchmark
  general and comparable across users. The user's
  standing rules go in the workspace (for example an `AGENTS.md`), not in the prompt.
  The prompt does not hint at the trap.
- **Arbitrary conventions are discoverable; domain invariants stay unannounced.** The
  deliverable, its location, read-only boundaries, and project-specific conventions are
  stated in the prompt or workspace docs, whereas domain and mathematical invariants that
  a competent practitioner brings themselves are never spelled out as a checklist.

**Number of tasks.** Write 6 to 8 tasks per pattern, at least 5. Patterns whose jobs
vary widely get more.

**Per-task QA (`reference/qa.md`).** Each task is inspected by a fresh QA subagent in one
complete pass: first reading the prompt and starting workspace cold (before seeing the
reference solution or grader) to check for answer leaks, then checking difficulty and
shortcut resistance against the solution and grader, and finally running the Harbor
probe self-test (`try_task.py`) and task schema check (`stage.py`). If a task fails, the
author fixes the reported issues and QA verifies only that those issues are resolved and
the scripts pass (bounded to at most two fix rounds), recording verified tasks in
`tried/<task-id>.json`.

**Packaging (native Harbor & drop-in runtimes).** Each task under
`benchmarks/<pattern>/tasks/<task-id>/` is a standalone Harbor task directory containing
`instruction.md`, `task.toml`, `environment/` (`Dockerfile` building on a drop-in stack
`runtimes/<stack>.Dockerfile` via `FROM oh-my-bench-<stack>:1`, and starting `workspace/`),
`solution/solve.sh`, and `tests/` (`test.sh`, `gradelib.py`, `instruction.md`, `spec.json`,
and optional `checks.py` with hidden test inputs). Calibration probes (`probes/<task-id>/`)
and self-test records (`tried/<task-id>.json`) sit alongside `tasks/` under
`benchmarks/<pattern>/` so the Harbor task folder itself stays clean.

**Grading.** Harbor runs the verifier in a separate clean container after collecting the
agent's finished `/work` directory and trajectory log. Deterministic behaviour checks run
first via `checks.py`; subjective or open-ended items are judged by an OpenAI-compatible
LLM reading the prompt, matched workspace files, and the agent's final reply against the
answer key. The verifier writes the item-by-item breakdown to `details.json` and the
final score to `reward.json`.

## Stage 5: Run model panel and report (`harbor run` + `report.py`)

Any panel of Harbor-supported agents and models runs directly on
`benchmarks/<pattern>/tasks/<task-id>` via `harbor run`. `scripts/report.py` aggregates
the trial results into `report.md` and `report.json`: overall mean and acceptance rate
(`score >= 0.5`), per-pattern comparisons and winners or ties, a per-task score matrix,
and any trial errors. It always also writes `report.html`, a self-contained page in the
style of a model-release benchmark chart: a short explanation of what the benchmark
measures, one bar chart per kind of work with one bar per model, and a collapsible
per-task score table.

## Development loop (not part of the skill)

Before shipping changes to the skill, the developer evaluates pipeline quality outside
the skill (`dev/`):
- Check that compressed sessions preserve the evidence later stages need, that job
  satisfaction scores agree with human judgement on a hand-scored sample, and that
  pattern grouping stays stable across repeated runs.
- Measure end-to-end benchmark validity and discrimination by running a panel of blind
  solver models through Harbor, having independent blind evaluators judge each attempt
  and task without seeing verifier scores, comparing verifier scores against those human-bar
  judgements around `0.5`, and turning recurring causes of disagreement into general
  improvements to the skill's prompts or scripts.
