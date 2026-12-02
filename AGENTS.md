# OhMyBench development

- The skill in `skills/oh-my-bench/` is the product. `SKILL.md` defines the workflow; scripts
  only do deterministic work (history parsing, Harbor runs, grading, reports).
- Tasks are 100% native Harbor tasks (`instruction.md`, `task.toml`, `environment/`,
  `solution/solve.sh`, `tests/`). Never maintain parallel or legacy task formats.
- The skill must run under any agent that can read a skill and use a shell (Claude Code,
  Codex). Do not depend on one agent's internal APIs.
- Scripts use the Python 3.11+ standard library only (`harbor` and `docker` are invoked as
  CLIs). Keep them small; prefer deleting code to adding layers. No audit/receipt/manifest
  files.
- Private data and runs live in `~/.oh-my-bench/`, never in this repo.
