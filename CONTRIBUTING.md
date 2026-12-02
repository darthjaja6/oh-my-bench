# Contributing to OhMyBench

Pull requests are welcome—especially drop-in modules that broaden supported coding harnesses and offline runtime stacks, as well as bug fixes and prompt improvements.

## How to contribute

1. Fork [darthjaja6/oh-my-bench](https://github.com/darthjaja6/oh-my-bench) and create a branch from `main`.
2. Make a focused change (keep helper scripts Python 3.11+ stdlib-only and free of private local history or data):
   - **New history source:** add `skills/oh-my-bench/scripts/sources/<harness>.py` implementing `iter_sessions(home: Path, wanted)` yielding `(session_id, files, parse_fn)` where `parse_fn()` returns `(record_dict, turns_list)` or `None`. See `codex.py` and `claude_code.py` for examples.
   - **New runtime stack:** add `skills/oh-my-bench/runtimes/<stack>.Dockerfile` (referenced in task Dockerfiles as `FROM oh-my-bench-<stack>:1`). Every image must include Python 3.10+, `git` with `safe.directory = "*"`, `curl`, `ca-certificates`, and `CMD ["sleep", "infinity"]`.
3. Verify your change locally:
   - History source: run `python3 skills/oh-my-bench/scripts/compress_history.py --out /tmp/omb-test` and check that sessions from your harness parse cleanly.
   - Runtime stack: build with `docker build -t oh-my-bench-<stack>:1 -f skills/oh-my-bench/runtimes/<stack>.Dockerfile skills/oh-my-bench/runtimes`.
4. Open a Pull Request against `main` with a brief summary of what you added or fixed and how you verified it.
