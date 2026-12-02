#!/usr/bin/env bash
# Developer tool: validate a workspace's Harbor benchmark, run a Harbor job config, and evaluate validity.
#   full_eval.sh WS JOB_CONFIG NAME
set -euo pipefail
WS=$1
JOB_CONFIG=$2
NAME=$3

DEV=$(cd "$(dirname "$0")" && pwd)
SCRIPTS="$DEV/../skills/oh-my-bench/scripts"
HARBOR="${HARBOR_BIN:-harbor}"
RUNS="$HOME/.oh-my-bench/runs/$NAME"
OUT="$HOME/.oh-my-bench/eval-verdicts/$NAME"

python3 "$SCRIPTS/stage.py" "$WS" tasks
python3 "$SCRIPTS/stage.py" "$WS" runtimes

mkdir -p "$RUNS" "$OUT"
EXTRA=()
JUDGE_KEY="${JUDGE_API_KEY:-${OPENAI_API_KEY:-}}"
[[ -n "$JUDGE_KEY" ]] && EXTRA+=(--ve "JUDGE_API_KEY=$JUDGE_KEY")
"$HARBOR" run -y --config "$JOB_CONFIG" --jobs-dir "$RUNS" ${EXTRA[@]+"${EXTRA[@]}"}
python3 "$SCRIPTS/report.py" "$WS/benchmarks" "$RUNS" --out "$RUNS/report.md" --json "$RUNS/report.json" --html "$RUNS/report.html"
python3 "$DEV/evaluate.py" quality "$WS/benchmarks" "$RUNS" "$OUT" "$WS" --jobs 6
python3 "$DEV/compare.py" "$WS/benchmarks" "$RUNS" "$OUT" | tee "$OUT/compare.txt"
python3 "$DEV/evaluate.py" analyse "$WS/benchmarks" "$RUNS" "$OUT" "$WS"
echo "finished: $RUNS/report.md and $OUT/compare.txt"
