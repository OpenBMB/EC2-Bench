# EC²-Bench Reproduction & Running Guide

This guide covers full benchmark setup, the two execution backends (`simple` vs. `openclaw`), routing policies, Docker / E2B runtimes, and result verification.

## 1. Choose a Backend

| Backend | Dependencies | Best For | Flag / CLI |
| :--- | :--- | :--- | :--- |
| **Simple Agent (`simple_agent/`)** | Pure Python or slim `runtime/Dockerfile.simple` | Fast local runs, Ollama/vLLM/SGLang/OpenAI prototyping, custom routers | `--backend simple` / `ec2-simple-agent` |
| **OpenClaw (`runtime/Dockerfile`)** *(Default)* | Docker + Node.js/OpenClaw | Exact reproduction of paper Tables 2 & 11 | `--backend openclaw` |

Both backends implement all 6 strategies and emit the same `chat.jsonl`, `cloud_assistant_audit.jsonl`, and `router_usage.json` schemas consumed by EC²-Bench graders and privacy auditing.

---

## 2. Download Task Workspaces

Task definitions live in `tasks/EC2Bench/`. Workspace files (including `gt/sensitive_items.json`) are hosted on:

- **Hugging Face**: [`chengpingan/EC2-Bench`](https://huggingface.co/datasets/chengpingan/EC2-Bench)
- **ModelScope**: [`pingan1112321/EC2-Bench`](https://modelscope.cn/datasets/pingan1112321/EC2-Bench)
- **Kaggle**: [`burkina/ec2-bench-edge-cloud-agents`](https://www.kaggle.com/datasets/burkina/ec2-bench-edge-cloud-agents)
- **Zenodo DOI**: [`10.5281/zenodo.25407564`](https://doi.org/10.5281/zenodo.25407564)

Download a single example workspace (pinned to the paper revision) to verify your setup:

```bash
python -m pip install -r requirements.txt huggingface_hub
hf download chengpingan/EC2-Bench --repo-type dataset \
  --revision 12f9107ff7cb05969f667282438592b3687ed29b \
  --include 'workspace/ACE_Bench/task_28_spreadsheet_summary/**' \
  --local-dir ./ec2bench-data
```

Omit `--include` to download all 128 task workspaces.

---

## 3. Running with the Pure-Python Simple Backend (`--backend simple`)

### Zero-Dependency Single-Task CLI

After `pip install -e .` (pure Python stdlib, no third-party packages required):

```bash
# Mock smoke test
ec2-simple-agent --task-file tasks/EC2Bench/EC2Bench_task_28_spreadsheet_summary.md \
  --mode delegation --workspace ./tmp_ws --output-dir ./tmp_out --mock

# Live OpenAI-compatible endpoints
EDGE_BASE_URL=http://localhost:11434/v1 EDGE_MODEL=qwen3:8b \
CLOUD_BASE_URL=https://api.openai.com/v1 CLOUD_MODEL=gpt-4o CLOUD_API_KEY="sk-..." \
python -m simple_agent.cli --task-file tasks/EC2Bench/EC2Bench_task_28_spreadsheet_summary.md \
  --mode advisory --workspace ./tmp_ws --output-dir ./tmp_out
```

### Batch Harness (Local Runtime)

```bash
pip install -e ".[eval]"
EDGE_BASE_URL=http://localhost:11434/v1 EDGE_MODEL=qwen3:8b \
CLOUD_BASE_URL=https://api.openai.com/v1 CLOUD_MODEL=gpt-4o CLOUD_API_KEY="sk-..." \
python scripts/run.py advisory --backend simple --runtime local \
  --data-root ./ec2bench-data --task-filter '^EC2Bench_task_28_' --repeat 1 --skip-preflight
```

### Lightweight Pure-Python Docker (`~10×` Smaller Image, No Node.js / OpenClaw)

```bash
docker build -f runtime/Dockerfile.simple -t ec2-bench-simple:latest .
DOCKER_IMAGE=ec2-bench-simple:latest python scripts/run.py advisory \
  --backend simple --runtime docker --data-root ./ec2bench-data \
  --task-filter '^EC2Bench_task_28_' --repeat 1
```

---

## 4. Paper-Exact OpenClaw Runner (`--backend openclaw`)

Start in the repository root with Python 3.11+ and an active virtual environment. First verify argument wiring without starting Docker or calling any model endpoint:

```bash
python scripts/run.py local-only --runtime docker \
  --task-filter '^EC2Bench_task_28_' --repeat 1 --parallel 1 --dry-run
```

Build the OpenClaw container image:

```bash
docker build -f runtime/Dockerfile -t ec2-bench-runtime:review .
```

Configure `EDGE_BASE_URL`, `EDGE_API_KEY` (optional for local Ollama/vLLM/SGLang—defaults to `"EMPTY"`), `JUDGE_BASE_URL`, `JUDGE_API_KEY`, and `JUDGE_MODEL` in your environment (see [`.env.example`](../.env.example)). [`configs/models.example.json`](../configs/models.example.json) expands environment placeholders **lazily** (only validating providers active for the selected strategy), or you can omit `--models-config` when `EDGE_BASE_URL` / `CLOUD_BASE_URL` are set directly.

Run one task end-to-end:

```bash
python scripts/run.py local-only --runtime docker --data-root ./ec2bench-data \
  --task-filter '^EC2Bench_task_28_' --repeat 1 --parallel 1 \
  --edge-model edge/Qwen/Qwen3.5-9B --models-config configs/models.example.json \
  --output-dir output/spreadsheet-smoke
```

For paper comparisons, run the full 128-task benchmark with `--repeat 3`.

---

## 5. Strategy & Routing Configuration

| Strategy | `scripts/run.py` | `eval/run_batch.py --run-mode` | Cloud Role |
| --- | --- | --- | --- |
| Edge-only | `local-only` | `local-only` | No cloud collaborator |
| Cloud-only | `cloud-only` | `cloud-only` | Runs the entire task |
| Query Routing | `query-routing` | `query-router` | External router selects cloud execution for the entire task |
| Per-step Routing | `per-step-routing` | `step-router-execute-glimpse` | External router sends selected steps to the cloud |
| Edge-controlled Delegation | `delegation` | `agentic_executor_router` | Edge requests execution of a step |
| Edge-controlled Advisory | `advisory` | `agentic-advisor` | Edge requests advice and continues to execute |

- **Query Routing**: defaults to the bundled [RouteLLM route table](../configs/query_router_routes.json) scored with `OPEA/routellm-e5-base-v2` and E5 mean pooling (selects cloud when `score > threshold`). Install `requirements-routing.txt` to score new prompts, or pass precomputed scores via `--scores-json`.
- **Per-step Routing**: uses the [published threshold table](../configs/per_step_thresholds.json) for supported model IDs. For an unlisted model, set `GLIMPSE_ENTROPY_THRESHOLD`.
- **Runtimes**: pass `--runtime docker` for local containers, or `--runtime e2b` with your own compatible template as documented in [`.env.example`](../.env.example).

---

## 6. Checking Results & Reporting Conventions

Each invocation reserves a fresh timestamped directory inside `--output-dir` containing per-task artifacts and `0_summary_*.json`.

- **Reporting checklist**: record the **task subset, runner commit, dataset revision, runtime, model and judge IDs, strategy, and repeat count** alongside completion, `Pass³`, cloud resource usage, edge FLOPs, and privacy exposure.
- **Cloud pricing**: defaults in [`configs/metrics.json`](../configs/metrics.json) match paper Table 12 (August 2026 snapshot). Set `MODEL_PRICING_FILE` to supply prices for new models and report the pricing snapshot alongside dollar estimates.
- **Variance & aggregation**: `overall_std` is the sample SD across task means; `repeat_overall_std` is the sample SD across repeat means. Resource totals aggregate the retained execution attempt for each task and repeat; incomplete transcripts or unreported provider usage preserve `observed_cost_usd` while leaving final `cost_usd` as `null`.
- **Privacy exposure**: unit-level equal-weighted exposure (`exposed_units / total_units`) macro-averaged across privacy-annotated tasks, reflecting annotated data disclosed to the cloud along the trajectory.
