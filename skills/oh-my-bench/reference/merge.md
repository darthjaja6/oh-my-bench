# Stage 1b: merge jobs that span sessions

Each session was analysed on its own, so one piece of work that spans sessions shows
up as several jobs. Examples:
- a fix that failed in one session and was finished in the next;
- a session restarted because its context filled up;
- the same document revised over several days.

Your job is to find these and merge them, so the user's work is counted and scored
correctly.

## Input

- `jobs.json`: every job, with `task`, `environment`, `location`, `satisfaction`
  and `score_reason`.
- `history/sessions.json`: each session's project folder and time.

Jobs in the same project that are close in time are the candidates. When unsure,
look at the turns with:

```
python3 $SKILL_DIR/scripts/show_history.py $WS <session> --turns <a>-<b>
```

## Rules

- Merge only jobs that are clearly the same piece of work with the same goal. Similar
  work on a different goal (a second bug, a new survey) stays separate.
- When in doubt, do not merge.
- For each merge, write a new `task` and `environment` covering the whole job.
- Re-score `satisfaction` for the whole job with the rubric in
  [jobs.md](jobs.md). A job that failed twice before it succeeded is one experience,
  usually a 2 or a 3, not an average of the parts.

## Output

Write `merge.json`. An empty list is a valid answer.

```json
{"merges": [
  {"merged_from": ["<job id>", "<job id>"],
   "task": "...",
   "environment": "...",
   "satisfaction": 2,
   "score_reason": "..."}
]}
```

Then run:

```
python3 $SKILL_DIR/scripts/stage.py $WS merge
```

It checks the format and writes `jobs-merged.json`, in which the merged jobs replace
their parts and keep all of their locations.
