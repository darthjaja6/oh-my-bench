# Stage 2: group jobs into work patterns

You group the user's jobs into the kinds of work they repeatedly hand to agents.

## Input

`grouping-input.json`: every job's `id`, `task`, `environment` and `location`. It
deliberately leaves out how each job went (`satisfaction` and `score_reason`), so that
you group by **what the work is**, not by whether it succeeded. Do not open `jobs.json`
or `jobs-merged.json`. If a description is ambiguous, look at the job's turns via its
`location`:

```
python3 $SKILL_DIR/scripts/show_history.py $WS <session> --turns <a>-<b>
```

## How to group

- A pattern is a kind of deliverable on a kind of material. For example: fixing a
  defect in an existing codebase, writing a literature survey from papers, auditing
  documents for consistency.
- Do not group by domain or tool alone.
- **Granularity test:** jobs belong together if one kind of task and one way of
  grading could test them all, so that five to eight tasks could represent the group.
  - Too broad ("programming", "research") makes a meaningless benchmark.
  - Too narrow (one group per project) gives dozens of groups.
- Every job goes into exactly one pattern or into `unassigned`. Use `unassigned` for
  jobs that fit nowhere, rather than forcing them into a group.
- A small group is fine if its jobs clearly belong together.

## Naming

Each pattern gets a `name` and a `description` written **for the user**. Reading
them, the user should think "yes, I do this all the time".
- Use plain words, in the second person if it reads naturally. For example: "You ask
  the agent to read an unfamiliar repository and tell you what state it is really
  in."
- One or two sentences.
- No internal words such as "cluster" or "job".

## Output

Write `patterns.json`:

```json
{"patterns": [
  {"id": "kebab-case-id",
   "name": "Short name",
   "description": "One or two plain sentences for the user.",
   "jobs": ["<job id>", "..."]}
 ],
 "unassigned": ["<job id>", "..."]}
```

Then run:

```
python3 $SKILL_DIR/scripts/stage.py $WS patterns
```

It checks that every job is placed exactly once, and adds to each pattern:
- `size` and `scored` (jobs with a satisfaction score);
- `low_count`, the number of jobs scored 1 or 2, and `low_share`, that number over
  `scored`.

# Stage 3: select the patterns to benchmark

Choose at most 6 patterns. Each becomes one benchmark. Input: `patterns.json` with its
numbers.

1. **First exclude patterns that cannot be tested offline** in a Docker container with
   no network, before any ranking. Examples:
   - robotics or other hardware;
   - GPU training;
   - GUI or desktop work;
   - anything needing live internet, accounts or paid services;
   - judgements that need a human to look at images or video.

   Judge by the pattern's **essential** work, not by everything its real jobs
   touched.
   - **Testable:** work whose essence is reading, analysing, deciding or writing,
     because the material can be supplied as files. Examples:
     - research from sources, where the sources are put in the workspace;
     - reviewing code or documents;
     - writing from notes.
   - **Untestable:** work whose essence is acting on a live external system, such as
     hardware, an account, a remote service or a GUI, or that needs a GPU or a human
     to judge visuals.
2. Rank the rest by how often the work went badly for the user (`low_share`). Size
   only rules out patterns too small to judge (fewer than 5 scored jobs), and a pattern
   with no job scored 1 or 2 has no failure to test.
3. Choose at most 6. If fewer qualify, choose fewer. Do not pad.

Write `selection.json`. Every pattern appears once, as selected or excluded, with a
reason:

```json
{"selected": [{"pattern": "<id>", "reason": "..."}],
 "excluded": [{"pattern": "<id>", "reason": "..."}]}
```

Then run `python3 $SKILL_DIR/scripts/stage.py $WS selection`.
