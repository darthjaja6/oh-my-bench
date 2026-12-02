# Stage 4 QA: per-task verification

You own quality assurance for one Harbor task at
`$WS/benchmarks/<pattern>/tasks/<task-id>`. Do not edit files under `tasks/` or
`probes/` (beyond `try_task.py` syncing verifier assets).

On the **initial check** (when no prior findings are given), run all three steps below
in order so every genuine problem—answer leaks, shallow difficulty, probe or grading
flaws, and Harbor schema errors—surfaces in a single pass. On a **re-check after fixes**
(when given the initial check's findings), verify only that those reported findings are
resolved and that the deterministic scripts pass, without raising new issues on
untouched parts of the task.

## Initial check

Work through Steps 1, 2, and 3 in strict order. Never inspect `solution/` or `tests/`
during Step 1—once you have seen the ground truth, you can no longer judge cold answer
leakage honestly. Always complete Step 3 even when Step 1 or Step 2 finds problems, so
probe and schema errors surface in the same pass.

### Step 1: Cold workspace scan

Before opening or listing `solution/`, `tests/`, `benchmarks/<pattern>/probes/`,
`benchmarks/<pattern>/tried/`, `benchmarks/<pattern>/core.json`, or `task.toml`, read
only `instruction.md`, `environment/Dockerfile` (plus any build helper it invokes), and
`environment/workspace/`. Spend roughly 5–10 read or search steps inspecting the file
tree, workspace docs, code comments, logs, notes, and git history without running
multi-step experiments. Write down what you suspect is broken or required underneath
(and which exact files, docs, logs, or commits gave that away), and check whether any
generator script, seed, or unstripped build history leaked into `workspace/` or the
final Docker stage.

### Step 2: Ground-truth, difficulty, probe, and grading check

Now open `task.toml`, `benchmarks/<pattern>/core.json`, `solution/`, `tests/`, and
`benchmarks/<pattern>/probes/<task-id>/` and check four substantive requirements:

1. **Zero answer leaks.** Compare your cold Step 1 guess against `solution/` and
   `tests/spec.json`. Flag an issue if comments, names, logs, notes, git history,
   `instruction.md`, or Docker layers point at the hidden root cause—or if workspace
   docs spell out domain or methodological invariants so explicitly that your static
   Step 1 scan already identified most of the hidden causes without running an
   experiment.
2. **Genuine difficulty.** Flag an issue if the task reduces to a single local fix or
   shallow read in a miniature workspace rather than a coherent chain of interacting
   requirements and plausible distractors at a realistic scale, if it is padded with
   uncondensed routine setup or unrelated hard subproblems stitched together, or if
   `tests/spec.json` omits deterministic `checks` when the work leaves programmatically
   verifiable state in `/work`.
3. **Honest probes.** Check `probes.json` and each probe's `solve.sh`: `wrong` probes
   must cover the task's failure modes cleanly, `valid` probes must vary unpinned
   implementation choices rather than cloning `solution/solve.sh`, and every rubric item
   listed in a probe's `caught_by` must genuinely fail against that probe's output under
   the item's `criterion` and `key` (never mislabelled just to force a low synthetic
   score).
4. **Fair, shortcut-resistant grading.** Verify that `tests/checks.py` grades only
   domain invariants and conventions pinned in `instruction.md` or `/work` (never
   private implementation choices shared only with `solution/solve.sh` or brittle
   text-matching on prose), and that hidden fixtures for valid cases satisfy all domain
   invariants rather than cutting corners that sound validation would reject. Then test
   1–2 plausible shortcut attempts whenever `tests/spec.json` defines deterministic
   `checks` by placing an ad-hoc `solve.sh` in `<TEMP_DIR>`, running:
   ```bash
   python3 $SKILL_DIR/scripts/try_task.py $WS/benchmarks/<pattern>/tasks/<task-id> --attempt <TEMP_DIR>
   ```
   and removing `<TEMP_DIR>`. Flag an issue if an illegitimate shortcut passes the core
   `checks` that measure the skipped work, or if core items lack `gate`s (`0.0` to
   `0.4`) needed to keep partial or shortcut attempts below `0.5`.

### Step 3: Deterministic scripts

- **If Steps 1 and 2 passed with zero issues**, run `try_task.py --qa-pass` (which
  writes `tried/<task-id>.json` when all checks pass) followed by `stage.py`:
  ```bash
  python3 $SKILL_DIR/scripts/try_task.py $WS/benchmarks/<pattern>/tasks/<task-id> --qa-pass
  python3 $SKILL_DIR/scripts/stage.py $WS tasks <pattern> --task <task-id>
  ```
  Return `PASS` if both exit `0`; otherwise return `FAIL` with the script errors.
- **If Step 1 or Step 2 found any issue**, run `try_task.py` **without** `--qa-pass`
  (clearing any stale `tried/<task-id>.json` while still surfacing probe or lint errors)
  followed by `stage.py`:
  ```bash
  python3 $SKILL_DIR/scripts/try_task.py $WS/benchmarks/<pattern>/tasks/<task-id> || true
  python3 $SKILL_DIR/scripts/stage.py $WS tasks <pattern> --task <task-id>
  ```
  Combine all Step 1, Step 2, and Step 3 errors (ignoring the expected "not QA-verified"
  message from `stage.py`) and return `FAIL` with a concise numbered list (`file:line`,
  what failed, and what must hold).

## Re-check after fixes

Inspect only the edited files to verify each numbered issue from the initial report
(re-running any specific `--attempt` shortcut from that report to confirm the targeted
core `checks` now fail). If any reported issue remains unresolved, return `FAIL` naming
only that issue. Once all reported issues are resolved, run:

```bash
python3 $SKILL_DIR/scripts/try_task.py $WS/benchmarks/<pattern>/tasks/<task-id> --qa-pass
python3 $SKILL_DIR/scripts/stage.py $WS tasks <pattern> --task <task-id>
```

Return `PASS` when both scripts exit `0`; otherwise return `FAIL` with the remaining
script errors.
