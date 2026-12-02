# OhMyBench

**Do public benchmarks actually reflect your experience? You deserve your own personal benchmark.**

**OhMyBench** builds a personal benchmark directly from your coding-agent history—testing models on the work *you* actually hand off and where agents previously failed you, so you can pick the cheapest model that reliably handles each kind of your work.

![Example OhMyBench report](assets/example-report.png)
*Example output report (illustrative scores).*

## Quick Start

Requires Docker running locally. Paste this into your coding agent (Claude Code, Codex, etc.):

```text
Install https://github.com/darthjaja6/oh-my-bench and use it to build my personal benchmark and compare models on it.
```

Your agent installs the skill, mines your local history, builds the tasks under `~/.oh-my-bench/`, asks which models you want to compare, and generates `report.html`.

<details>
<summary>Or install manually first</summary>

```bash
npx skills add darthjaja6/oh-my-bench -g
```

Or clone and symlink directly:

```bash
git clone https://github.com/darthjaja6/oh-my-bench.git && cd oh-my-bench
mkdir -p ~/.claude/skills ~/.codex/skills ~/.agents/skills
ln -sfn "$PWD/skills/oh-my-bench" ~/.claude/skills/oh-my-bench
ln -sfn "$PWD/skills/oh-my-bench" ~/.codex/skills/oh-my-bench
ln -sfn "$PWD/skills/oh-my-bench" ~/.agents/skills/oh-my-bench
```

Then ask your agent: `Use oh-my-bench to build my personal benchmark and compare models on it.`
</details>

## How It Works

```mermaid
flowchart LR
    H["Local History"] --> P["Work Patterns"]
    P --> A["Synthetic Tasks"]
    A <--> Q["Blind QA"]
    Q --> R["Harbor Sandboxes"]
    R --> M["Visual Report"]
```

1. **Read your history** — Extracts the jobs you delegated across local agent sessions and scores how each went.
2. **Pick key work patterns** — Groups recurring work and selects up to 6 offline-testable patterns where agents struggled most.
3. **Build private tasks** — Recreates those workflows as synthetic **[Harbor](https://harborframework.com)** tasks (no private files copied), checked by a blind QA subagent against answer leaks.
4. **Compare models** — Runs any Harbor-supported models and harnesses in Docker sandboxes and writes `report.html`.

## Extending & Contributing

Capabilities are organized as small drop-in files so adding support is a single self-contained patch:
- **History sources:** `skills/oh-my-bench/scripts/sources/<harness>.py` (Codex and Claude Code built in)
- **Runtime stacks:** `skills/oh-my-bench/runtimes/<stack>.Dockerfile` (`python` built in)

When your agent hits an unsupported setup within offline-sandbox scope, it adds the missing module locally so your run succeeds—pull requests contributing new modules back upstream are welcome!

See [`design.md`](design.md) for architecture details and [`SKILL.md`](skills/oh-my-bench/SKILL.md) for the workflow specification. Released under [MIT](LICENSE).
