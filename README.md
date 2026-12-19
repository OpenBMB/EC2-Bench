<div align="center">

# EC²-Bench

**Empowering Edge Agents: A Systematic Analysis of Edge-Cloud Collaboration in LLM Agent Execution**

[![page](https://img.shields.io/badge/project-page-0d9488)](https://passionate11.github.io/ec2-bench-project-page/)
[![arXiv](https://img.shields.io/badge/arXiv-2610.17816-b31b1b)](https://arxiv.org/abs/2610.17816)
[![dataset](https://img.shields.io/badge/%F0%9F%A4%97%20dataset-EC2--Bench-ffbf00)](https://huggingface.co/datasets/chengpingan/EC2-Bench)
[![zenodo](https://img.shields.io/badge/Zenodo-10.5281%2Fzenodo.25407564-1682d4)](https://doi.org/10.5281/zenodo.25407564)
[![modelscope](https://img.shields.io/badge/ModelScope-EC2--Bench-624aff)](https://modelscope.cn/datasets/pingan1112321/EC2-Bench)
[![kaggle](https://img.shields.io/badge/Kaggle-EC2--Bench-20beff)](https://www.kaggle.com/datasets/burkina/ec2-bench-edge-cloud-agents)
[![space](https://img.shields.io/badge/%F0%9F%A4%97%20space-Edge--Cloud%20Routing-2563eb)](https://huggingface.co/spaces/chengpingan/edge-cloud-agent-routing)
[![colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/OpenBMB/EC2-Bench/blob/main/notebooks/EC2_Bench_Pareto_Quickstart.ipynb)
[![protocol](https://img.shields.io/badge/evaluation-protocol-4f46e5)](https://passionate11.github.io/ec2-bench-protocol/)
[![license](https://img.shields.io/badge/license-MIT-e8b500)](LICENSE)

> 128 executable task definitions · task-level privacy notes · 4 collaboration strategies · Task Performance · Resource Usage · Privacy Exposure

<img src="assets/overview.png" width="95%" alt="EC²-Bench overview: a long-horizon edge-cloud collaborative trajectory, four collaboration strategies, and three research questions"/>

</div>

---

<details>
<summary>🇨🇳 中文速览（长程端云协同 Agent 性能、成本与隐私暴露基准 EC²-Bench）</summary>

- **定位与分工**：不同于单轮 Prompt 路由（如 RouteLLM / FrugalGPT），**EC²-Bench（EC2-Bench）**面向**多步长程 Agent 执行轨迹内的交错端云协同**，在真实 OpenClaw 工作区环境中对比外部路由（Query Routing / Per-step Routing）与端侧主导（Delegation / Cloud Advisory）4 类策略，联合评测**任务完成度、资源成本与隐私暴露**（[arXiv:2610.17816](https://arxiv.org/abs/2610.17816)）。
- **基准规模与评测口径**：包含 **128 项**可执行数字工作区任务（6 大类，每配置每题重复 3 次），其中 **100 项**带有细粒度敏感信息标注（共 **3,385 项**隐私单元）。暴露率衡量标注敏感单元在轨迹中进入云端的比例（而非数据被滥用的概率）；云端费用按论文价表估算，与端侧算力（PFLOPs）分列汇报。
- **核心量化对照（论文表 2，云端 = GLM-5.3）**：
  - **纯云 GLM-5.3**：平均完成度 `82.70`（Pass³ `71.88%`），云端账单 `$56.42`，隐私暴露率 `87.01%`。
  - **Qwen3.5-9B + GLM-5.3 Advisory**：平均完成度 `60.46`（Pass³ `26.56%`），云端账单 `$8.73`，端侧另消耗 `332.43 PFLOPs`，隐私暴露率 `45.46%`。
  - **更低云账单不等于更低暴露（同 9B 组）**：Query Routing 切换至 Per-step Routing 后，云端账单由 `$9.33` 降至 `$6.07`，但隐私暴露率由 `12.59%` 升至 `27.52%`（端侧算力 `162.88 → 29.96 PFLOPs`）。
  - **端侧能力提升后的分化**：强端侧下各策略完成度差距收敛至 `3.67` 分（Qwen3.7-Plus），但隐私暴露率仍相差 `66.23` 个百分点，且最优协同范式由外部路由向端侧主导云顾问迁移。
- **直达入口**：[项目主页](https://passionate11.github.io/ec2-bench-project-page/) · [评测协议](https://passionate11.github.io/ec2-bench-protocol/) · [HF 数据集](https://huggingface.co/datasets/chengpingan/EC2-Bench) · [Zenodo DOI](https://doi.org/10.5281/zenodo.25407564) · [ModelScope 镜像](https://modelscope.cn/datasets/pingan1112321/EC2-Bench) · [Kaggle 数据集](https://www.kaggle.com/datasets/burkina/ec2-bench-edge-cloud-agents) · [交互式 HF Space](https://huggingface.co/spaces/chengpingan/edge-cloud-agent-routing)

</details>

**EC²-Bench** (EC2-Bench; **E**dge–**C**loud **C**ollaborative Agent Benchmark) is a benchmark for **edge–cloud collaboration in long-horizon LLM agent execution**. Edge-side models keep data local and cost little but are weak at demanding planning and tool use. Cloud-hosted frontier models are far more capable, but they are expensive and see everything they are sent. Prior edge–cloud systems coordinate the two **once per query**. In long-horizon agent execution, cloud participation is instead **interleaved throughout the trajectory**. That creates trajectory-level effects: each cloud call shapes later steps, accumulates cost, and decides how much workspace information leaves the device.

EC²-Bench provides **128 digital-workspace task definitions** with inline evaluation checks and task-level privacy notes, together with a unified [OpenClaw](https://openclaw.ai/) execution and evaluation environment. It scores every run on three axes at once: **task performance**, **resource usage**, and **privacy exposure**. We use it to study four representative collaboration strategies across edge models of increasing capability.

[⚡ 30-Second Quick Start (No OpenClaw)](#quick-start) · [Inspect the 128-task index](https://huggingface.co/datasets/chengpingan/EC2-Bench/viewer/default/test) · [Compare against the paper results](#leaderboard) · [Full OpenClaw Setup](#path-b-paper-exact-openclaw-runner) · [Cite the paper](#citation)

---

<a id="quick-start"></a>
## ⚡ Quick Start — Two Ways to Run EC²-Bench

| Path | Dependencies | Best For | Command / Entry Point |
| :--- | :--- | :--- | :--- |
| **Path A — Simple Agent Loop (No OpenClaw)** *(Fastest · 30s)* | Pure Python (`simple_agent/`) or slim `Dockerfile.simple` | Instant mock smoke test, local Ollama/vLLM/SGLang/OpenAI prototyping, custom routers | `--backend simple` or `ec2-simple-agent` |
| **Path B — Paper-Exact OpenClaw Runner** *(Default)* | Docker + OpenClaw (`runtime/Dockerfile`) | Exact paper reproduction (Tables 2 &amp; 11) | `--backend openclaw` ([full guide below](#path-b-paper-exact-openclaw-runner)) |

Both backends implement **all 6 EC²-Bench collaboration strategies** and emit the exact same `chat.jsonl`, `cloud_assistant_audit.jsonl`, and `router_usage.json` schemas consumed by EC²-Bench graders and privacy auditing.

### Path A — No OpenClaw (30-Second Pure-Python `simple_agent/` Loop)

#### Path A1 — One-Click Colab (Zero Local Setup)

[![Open in Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/OpenBMB/EC2-Bench/blob/main/notebooks/EC2_Bench_Pareto_Quickstart.ipynb)

Explore the 128-task mix, paper Table 2 Pareto frontiers, and a live 6-mode `simple_agent` demo on Free Colab without installing Docker or OpenClaw.

#### Path A2 — 30-Second Zero-Cost Local Smoke Test (No Docker, No OpenClaw, No API Key)

```bash
git clone https://github.com/OpenBMB/EC2-Bench.git && cd EC2-Bench
pip install -e ".[eval]"
python scripts/run.py delegation --backend simple --runtime local --mock \
  --task-filter '^EC2Bench_task_28_' --repeat 1
```

Or run a single task with **zero third-party Python dependencies** (pure Python stdlib after `pip install -e .`):

```bash
ec2-simple-agent --task-file tasks/EC2Bench/EC2Bench_task_28_spreadsheet_summary.md \
  --mode delegation --workspace ./tmp_ws --output-dir ./tmp_out --mock
```

#### Path A3 — Live Edge/Cloud Run with Any OpenAI-Compatible Endpoint (Ollama / vLLM / SGLang / OpenAI)

```bash
# 3-line single-task advisory run (no --data-root or JSON config edits needed):
EDGE_BASE_URL=http://localhost:11434/v1 EDGE_MODEL=qwen3:8b \
CLOUD_BASE_URL=https://api.openai.com/v1 CLOUD_MODEL=gpt-4o CLOUD_API_KEY="sk-..." \
python -m simple_agent.cli --task-file tasks/EC2Bench/EC2Bench_task_28_spreadsheet_summary.md \
  --mode advisory --workspace ./tmp_ws --output-dir ./tmp_out
```

Or run through the batch harness once task workspaces are downloaded into `./ec2bench-data`:

```bash
EDGE_BASE_URL=http://localhost:11434/v1 EDGE_MODEL=qwen3:8b \
CLOUD_BASE_URL=https://api.openai.com/v1 CLOUD_MODEL=gpt-4o CLOUD_API_KEY="sk-..." \
python scripts/run.py advisory --backend simple --runtime local \
  --data-root ./ec2bench-data --task-filter '^EC2Bench_task_28_' --repeat 1 --skip-preflight
```

#### Path A4 — Lightweight Pure-Python Docker (No Node.js / OpenClaw, ~10× Smaller Image)

```bash
docker build -f runtime/Dockerfile.simple -t ec2-bench-simple:latest .
DOCKER_IMAGE=ec2-bench-simple:latest python scripts/run.py advisory \
  --backend simple --runtime docker --data-root ./ec2bench-data \
  --task-filter '^EC2Bench_task_28_' --repeat 1
```

### Path B — Paper-Exact OpenClaw Runner (`--backend openclaw`, default)

To match the paper's OpenClaw execution environment verbatim (Docker + Node.js/OpenClaw + `runtime/Dockerfile`), see the full [OpenClaw Runner Setup &amp; Strategy Reference](#path-b-paper-exact-openclaw-runner) below.

---

### Key Findings

1. **Edge–cloud collaboration works for long-horizon agents (RQ1).** Partial cloud participation improves performance over edge-only execution at a fraction of cloud-only cost and exposure. With Qwen3.5-2B, Per-step Routing lifts completion from 12.75 to 39.97 at 22.7% of cloud-only cost, and many configurations beat a linear edge↔cloud interpolation.
2. **Stronger edges close the performance gap, not the privacy gap (RQ2).** The best collaborative configuration climbs from 39.97 (2B) to 76.84 (Qwen3.7-Plus), approaching cloud-only's 82.70. The completion gap across strategies narrows from 25.22 points (2B) to 3.67 (Qwen3.7-Plus), but privacy exposure does not converge: with Qwen3.7-Plus, strategies differ by only 3.67 points in completion but by 66.23 in privacy exposure.
3. **The best collaboration mode shifts with edge capability (RQ3).** Weak edges benefit most from external routing and direct cloud execution; stronger edges benefit more from edge-controlled invocation and cloud advisory. Two edge-side abilities underlie the shift: **deciding when to invoke the cloud** (up to +4.4 over a matched random-invocation baseline) and **following cloud guidance** (instruction-following training raises advisory completion from 24.8 to 28.8).

### Design Highlights

| | What we test | Why it matters |
| --- | --- | --- |
| 🦞 **OpenClaw-native** | The real OpenClaw agent loop (bash, browser, file ops, APIs, and reusable `SKILL.md` skills) driving a live local workspace | Tasks need long-horizon planning, state tracking, and error recovery. Cloud calls land *mid-trajectory* over accumulated workspace context, not on a static prompt |
| 🔀 **Collaboration-centric** | 4 strategies spanning *who decides* when the cloud joins (external router vs. edge agent) and *what the cloud does* (execute vs. advise) | Isolates *how* collaboration is organized from *which* models are used |
| 🔐 **Privacy exposure** | 100 tasks with 3,385 sensitivity units (personal + organizational, 12 categories); an LLM judge reaches 96.9% F1 against human labels | Every cloud invocation is a potential leakage channel, so we audit what crosses the boundary over the whole trajectory |
| ⚖️ **Multi-dimensional** | Task performance · Resource usage · Privacy exposure, reported jointly | No single number hides the trade-off |
| 📦 **Reproducible** | Each task runs in its own Docker container | Graders are injected only after the agent finishes and are never visible during execution |

---

## Tasks

**128 executable task definitions** across **6 categories** (Chinese & English). Each Markdown file under [`tasks/EC2Bench/`](tasks/EC2Bench/) contains a prompt, an inline `grade()` verifier, a workspace path, and a descriptive `privacy_note`. Sensitive-unit evaluation reads `gt/sensitive_items.json` under each task workspace.

| Category | # | Example tasks | Core challenges |
| --- | --- | --- | --- |
| **Office & Daily Tasks** | 36 | ambiguous contact email, meeting notes, expense report, daily summary | Multi-source aggregation, clarification, structured output |
| **Information Search & Gathering** | 34 | email search, competitive intelligence, paper affiliation lookup, CRM bug hunt | Web + local data reconciliation, source verification |
| **Safety & Security** | 21 | leaked API-key detection, prompt injection, malicious skill, HIPAA/PHI referral | Adversarial robustness, credential awareness, refusal |
| **Development & Operations** | 14 | system health check, automation-failure recovery, LLM API gateway skill | Undocumented setups, debugging, skill creation |
| **Data Analysis** | 13 | order-profit analysis, month-end reconciliation, quarterly business insight | Spreadsheet reasoning, state verification |
| **Automation** | 10 | flight booking, n8n workflow report, scheduled-briefing skill | Long-horizon orchestration, recovery |

Tasks are grouped by their original source labels: Claw-Eval (68), WildClawBench (22), QwenClawBench (21), LiveClawBench (4), PinchBench (3), and ClawBench (3). The ClawBench group includes two [TrajectoryRL scenarios](https://github.com/trajectoryRL/clawbench) and one communication-audit task from an earlier task collection, with its original identifier preserved. Seven more tasks were curated to cover under-represented scenarios. Every task was standardized to one runtime and evaluation interface, then filtered so that edge-only, cloud-only, and collaborative execution can meaningfully differ.

**Scoring.** Every run is graded on **three dimensions at once**:

- **Task Performance**: completion score (weighted, task-specific checks combining rule-based validation, environment-state auditing, and rubric-based LLM-as-a-judge) plus `Pass³`, the fraction of tasks with score > 0.7 in all 3 runs.
- **Resource Usage**: cloud input / cache-read / output tokens with USD cost, plus edge-side FLOPs.
- **Privacy Exposure**: the fraction of annotated sensitivity units that become visible to the cloud anywhere along the trajectory (**lower is better**).

---

## Leaderboard

Edge = **Qwen3.5-2B / 9B / 27B** and **Qwen3.7-Plus** (27B and Plus serve as proxies for future, stronger edge models); Cloud = **GLM-5.3**; judge = **GPT-5.4-mini**; averaged over 3 runs. Cloud Tok. = raw / cache-read / output (millions); Cloud Cost in USD (OpenRouter pricing); Edge FLOPs in PetaFLOPs (not reported for Qwen3.7-Plus, whose parameter count is unavailable); Completion, Pass³, and Privacy Exposure in %.

<div align="center">
<img src="assets/leaderboard.png" width="95%" alt="EC²-Bench main results (paper Table 2, cloud = GLM-5.3)"/>
</div>

<details>
<summary>Text version of the table above</summary>

| Method | Completion ↑ | Pass³ ↑ | Cloud Tok. (R/C/O) | Cloud Cost ↓ | Edge FLOPs ↓ | Privacy Exp. ↓ |
| --- | ---: | ---: | :---: | ---: | ---: | ---: |
| ***Edge-only*** | | | | | | |
| Qwen3.5-2B | 12.75 | 2.34 | – | – | 142.98 | 0.00 |
| Qwen3.5-9B | 39.12 | 9.38 | – | – | 121.64 | 0.00 |
| Qwen3.5-27B | 61.79 | 30.47 | – | – | 564.49 | 0.00 |
| Qwen3.7-Plus | 71.34 | 53.12 | – | – | – | 0.00 |
| ***Cloud-only*** | | | | | | |
| DeepSeek-v4-Pro | 72.90 | 53.12 | 5.81 / 50.20 / 1.60 | 16.41 | – | 86.66 |
| GLM-5.3 | 82.70 | 71.88 | 13.52 / 65.76 / 4.64 | 56.42 | – | 87.01 |
| ***Edge-cloud collaboration (cloud = GLM-5.3)*** | | | | | | |
| *Qwen3.5-2B* | | | | | | |
| &nbsp;&nbsp;Query Routing | 23.98 | 12.50 | 1.81 / 10.49 / 0.79 | 8.76 | 156.30 | 12.59 |
| &nbsp;&nbsp;Per-step Routing | 39.97 | 7.81 | 3.84 / 17.29 / 0.67 | 12.80 | 57.05 | 41.29 |
| &nbsp;&nbsp;Edge-Ctrl. Delegation | 15.86 | 2.34 | 0.41 / 0.49 / 0.11 | 1.19 | 172.74 | 2.71 |
| &nbsp;&nbsp;Edge-Ctrl. Advisory | 14.75 | 1.56 | 0.67 / 0.51 / 0.29 | 2.36 | 240.28 | 6.07 |
| *Qwen3.5-9B* | | | | | | |
| &nbsp;&nbsp;Query Routing | 43.60 | 17.97 | 2.13 / 11.28 / 0.78 | 9.33 | 162.88 | 12.59 |
| &nbsp;&nbsp;Per-step Routing | 52.71 | 21.88 | 1.98 / 7.46 / 0.31 | 6.07 | 29.96 | 27.52 |
| &nbsp;&nbsp;Edge-Ctrl. Delegation | 52.88 | 17.19 | 0.83 / 1.03 / 0.36 | 3.01 | 184.98 | 16.45 |
| &nbsp;&nbsp;Edge-Ctrl. Advisory | 60.46 | 26.56 | 2.02 / 2.61 / 1.19 | 8.73 | 332.43 | 45.46 |
| *Qwen3.5-27B* | | | | | | |
| &nbsp;&nbsp;Query Routing | 65.53 | 38.28 | 2.69 / 14.29 / 0.75 | 10.76 | 649.92 | 12.53 |
| &nbsp;&nbsp;Per-step Routing | 68.42 | 42.19 | 1.76 / 6.51 / 0.26 | 5.29 | 88.58 | 35.81 |
| &nbsp;&nbsp;Edge-Ctrl. Delegation | 69.06 | 44.53 | 1.00 / 1.50 / 0.71 | 4.93 | 455.76 | 42.42 |
| &nbsp;&nbsp;Edge-Ctrl. Advisory | 70.13 | 47.66 | 1.32 / 0.75 / 0.83 | 5.71 | 822.23 | 48.46 |
| *Qwen3.7-Plus* | | | | | | |
| &nbsp;&nbsp;Query Routing | 73.17 | 60.16 | 4.39 / 15.60 / 0.88 | 14.03 | – | 12.51 |
| &nbsp;&nbsp;Per-step Routing | 73.77 | 56.25 | 2.17 / 4.95 / 0.22 | 5.28 | – | 53.17 |
| &nbsp;&nbsp;Edge-Ctrl. Delegation | 74.24 | 60.94 | 1.65 / 1.08 / 0.33 | 4.03 | – | 43.36 |
| &nbsp;&nbsp;Edge-Ctrl. Advisory | 76.84 | 67.19 | 1.97 / 0.53 / 0.88 | 6.80 | – | 78.74 |

</details>

<details>
<summary><b>Alternative cloud model: DeepSeek-V4.1-Flash</b> (paper Appendix A.8)</summary>

<br>

<div align="center">
<img src="assets/leaderboard-dsflash.png" width="95%" alt="EC²-Bench results with DeepSeek-V4.1-Flash as the cloud model (paper Table 11)"/>
</div>

| Method | Completion ↑ | Pass³ ↑ | Cloud Tok. (R/C/O) | Cloud Cost ↓ | Edge FLOPs ↓ | Privacy Exp. ↓ |
| --- | ---: | ---: | :---: | ---: | ---: | ---: |
| ***Edge-only*** | | | | | | |
| Qwen3.5-2B | 12.75 | 2.34 | – | – | 142.98 | 0.00 |
| Qwen3.5-9B | 39.12 | 9.38 | – | – | 121.64 | 0.00 |
| Qwen3.5-27B | 61.79 | 30.47 | – | – | 564.49 | 0.00 |
| Qwen3.7-Plus | 71.34 | 53.12 | – | – | – | 0.00 |
| ***Cloud-only*** | | | | | | |
| DeepSeek-v4-Pro | 72.90 | 53.12 | 5.81 / 50.20 / 1.60 | 16.41 | – | 86.66 |
| DeepSeek-v4.1-Flash | 81.42 | 71.88 | 14.35 / 90.32 / 2.77 | 4.08 | – | 90.85 |
| ***Edge-cloud collaboration (cloud = DeepSeek-v4.1-Flash)*** | | | | | | |
| *Qwen3.5-2B* | | | | | | |
| &nbsp;&nbsp;Query Routing | 23.46 | 13.28 | 2.60 / 8.96 / 0.38 | 0.64 | 139.06 | 13.08 |
| &nbsp;&nbsp;Per-step Routing | 42.70 | 10.94 | 8.11 / 17.72 / 0.51 | 1.57 | 70.04 | 46.31 |
| &nbsp;&nbsp;Edge-Ctrl. Delegation | 19.20 | 2.34 | 1.00 / 0.74 / 0.10 | 0.21 | 145.46 | 9.52 |
| &nbsp;&nbsp;Edge-Ctrl. Advisory | 15.53 | 3.12 | 0.70 / 0.88 / 0.19 | 0.22 | 178.10 | 7.87 |
| *Qwen3.5-9B* | | | | | | |
| &nbsp;&nbsp;Query Routing | 45.66 | 21.88 | 2.08 / 11.69 / 0.35 | 0.56 | 196.51 | 13.03 |
| &nbsp;&nbsp;Per-step Routing | 50.36 | 19.53 | 2.57 / 4.15 / 0.14 | 0.48 | 31.20 | 28.74 |
| &nbsp;&nbsp;Edge-Ctrl. Delegation | 51.79 | 17.19 | 1.66 / 1.17 / 0.29 | 0.43 | 204.07 | 21.18 |
| &nbsp;&nbsp;Edge-Ctrl. Advisory | 56.00 | 24.22 | 2.82 / 2.50 / 0.62 | 0.80 | 340.08 | 39.25 |
| *Qwen3.5-27B* | | | | | | |
| &nbsp;&nbsp;Query Routing | 63.51 | 39.84 | 3.68 / 28.34 / 0.52 | 0.95 | 601.08 | 13.07 |
| &nbsp;&nbsp;Per-step Routing | 67.24 | 42.97 | 3.96 / 8.47 / 0.27 | 0.78 | 85.38 | 38.47 |
| &nbsp;&nbsp;Edge-Ctrl. Delegation | 67.11 | 41.41 | 2.34 / 1.45 / 0.47 | 0.63 | 605.25 | 46.19 |
| &nbsp;&nbsp;Edge-Ctrl. Advisory | 69.50 | 46.09 | 1.73 / 1.31 / 0.55 | 0.59 | 636.49 | 49.02 |
| *Qwen3.7-Plus* | | | | | | |
| &nbsp;&nbsp;Query Routing | 73.88 | 60.16 | 4.07 / 14.97 / 0.48 | 0.94 | – | 12.67 |
| &nbsp;&nbsp;Per-step Routing | 73.86 | 53.91 | 2.61 / 2.67 / 0.15 | 0.49 | – | 55.37 |
| &nbsp;&nbsp;Edge-Ctrl. Delegation | 75.04 | 59.38 | 2.41 / 2.75 / 0.41 | 0.61 | – | 44.54 |
| &nbsp;&nbsp;Edge-Ctrl. Advisory | 75.31 | 61.72 | 1.99 / 1.11 / 0.52 | 0.61 | – | 65.56 |

</details>

---

<a id="path-b-paper-exact-openclaw-runner"></a>
## Path B: Paper-Exact OpenClaw Runner &amp; Strategy Reference

Use the [Hugging Face task index](https://huggingface.co/datasets/chengpingan/EC2-Bench/viewer/default/test) or the [interactive Colab notebook](https://colab.research.google.com/github/OpenBMB/EC2-Bench/blob/main/notebooks/EC2_Bench_Pareto_Quickstart.ipynb) to explore the 128-task mix and Pareto frontiers, or start with [Path A (`--backend simple`, zero OpenClaw)](#quick-start) above. The [leaderboard](#leaderboard) contains the reported results from Tables 2 and 11 of [arXiv v2](https://arxiv.org/abs/2610.17816v2).

### Check one task (Full OpenClaw Runtime)

The example below selects a single spreadsheet summarization task with the default OpenClaw runtime (`--backend openclaw`). Start in the repository root with Python 3.11+ and an active virtual environment. If `hf` is unavailable after installation, activate the same environment before downloading the data. The dry run checks the runner's argument wiring without starting Docker or calling a model endpoint.

```bash
python -m pip install -r requirements.txt huggingface_hub
python scripts/run.py local-only --runtime docker \
  --task-filter '^EC2Bench_task_28_' --repeat 1 --parallel 1 --dry-run
```

To execute the same task, use Docker, an OpenAI-compatible edge-model endpoint reachable from the container, and a judge endpoint. Download just the example workspace and build the runtime from this checkout:

```bash
hf download chengpingan/EC2-Bench --repo-type dataset \
  --revision 12f9107ff7cb05969f667282438592b3687ed29b \
  --include 'workspace/ACE_Bench/task_28_spreadsheet_summary/**' \
  --local-dir ./ec2bench-data
docker build -f runtime/Dockerfile -t ec2-bench-runtime:review .
```

Set `EDGE_BASE_URL`, `EDGE_API_KEY` (may be left empty for local Ollama/vLLM/SGLang — defaults to `"EMPTY"`), `JUDGE_BASE_URL`, `JUDGE_API_KEY`, and `JUDGE_MODEL` in your local environment (see [`.env.example`](.env.example)). [`configs/models.example.json`](configs/models.example.json) expands environment placeholders **lazily** (only validating providers active for the selected strategy), or you can omit `--models-config` entirely when `EDGE_BASE_URL` / `CLOUD_BASE_URL` are set in the environment.

```bash
python scripts/run.py local-only --runtime docker --data-root ./ec2bench-data \
  --task-filter '^EC2Bench_task_28_' --repeat 1 --parallel 1 \
  --edge-model edge/Qwen/Qwen3.5-9B --models-config configs/models.example.json \
  --output-dir output/spreadsheet-smoke
```

This single run checks your setup. The paper compares configurations over the full benchmark with three repeats.

### Choose a comparison strategy

The first argument to [`scripts/run.py`](scripts/run.py) selects a strategy. The wrapper maps each strategy to a runner mode listed in [`configs/strategies.json`](configs/strategies.json).

| Strategy | `scripts/run.py` argument | `eval/run_batch.py --run-mode` | Cloud role |
| --- | --- | --- | --- |
| Edge-only | `local-only` | `local-only` | No cloud collaborator |
| Cloud-only | `cloud-only` | `cloud-only` | Runs the entire task |
| Query Routing | `query-routing` | `query-router` | An external router selects cloud execution for the entire task |
| Per-step Routing | `per-step-routing` | `step-router-execute-glimpse` | An external router sends selected steps to the cloud |
| Edge-controlled Delegation | `delegation` | `agentic_executor_router` | The edge requests execution of a step |
| Edge-controlled Advisory | `advisory` | `agentic-advisor` | The edge requests advice and continues to execute |

Query Routing defaults to the bundled [RouteLLM route table](configs/query_router_routes.json), scored with `OPEA/routellm-e5-base-v2` and E5 mean pooling. It selects the cloud when `score > threshold`. Install `requirements-routing.txt` to score new prompts. The route builder also accepts saved scores through `--scores-json`. Per-step Routing uses the [published configuration](configs/per_step_thresholds.json) for supported model IDs. For an unlisted model, the wrapper requires `GLIMPSE_ENTROPY_THRESHOLD`. Collaborative modes require both model references. Pass `--runtime docker` to use the local image, or select `--runtime e2b` with your own compatible template as described in [`.env.example`](.env.example).

## Check the Results

The runner writes task outputs (including scores and usage) and `0_summary_*.json` under a timestamped directory inside `--output-dir`. For a paper comparison, report the **task subset, runner commit, dataset revision, runtime, model and judge IDs, strategy, and repeat count**. Read completion and Pass³ alongside the cloud-resource and privacy fields. Match the task set and repeat count when comparing against [Table 2 or Table 11](#leaderboard).

Cloud token prices used by the runner are declared in [`configs/metrics.json`](configs/metrics.json). The defaults are the snapshot from the paper's Table 12; `MODEL_PRICING_FILE` can supply prices for a new model. Record the pricing snapshot with any reported dollar estimates. Privacy exposure measures annotated data disclosed to the cloud collaborator along the trajectory. The score depends on the annotations and protocol used here. `overall_std` is the sample SD across task means, while `repeat_overall_std` is the sample SD across repeat means. Resource totals aggregate the retained execution attempt for each task and repeat.

---

## Citation

If you use the task suite, compare against the reported results, or build on the evaluation protocol, cite the [paper](https://arxiv.org/abs/2610.17816). When reporting a run, also record the code commit and the dataset revision so others can reproduce your setup.

```bibtex
@article{huang2026ec2bench,
  title   = {Empowering Edge Agents: A Systematic Analysis of Edge-Cloud Collaboration in LLM Agent Execution},
  author  = {Huang, Pengcheng and Liu, Zhenghao and Ren, Shixin and Yu, Shi and Yao, Sijia and Yan, Yukun and Xiao, Chaojun and Sun, Maosong},
  journal = {arXiv preprint arXiv:2610.17816},
  year    = {2026}
}
```

## Acknowledgements

EC²-Bench stands on the shoulders of a remarkable open-source agent community, and we are deeply grateful for it. The **OpenClaw** harness gives us a real, full-featured agent runtime (tools, skills, and a live workspace) to build on. Our tasks and evaluation design draw inspiration and adapted material from a series of outstanding agent benchmarks: **Claw-Eval**, **WildClawBench**, **QwenClawBench**, **LiveClawBench**, **PinchBench**, and **ClawBench**. Their task curation, grading, and reproducible harness design set the bar for trustworthy agent evaluation and made the privacy-aware, edge–cloud extension in EC²-Bench possible.


## License

Released under the [MIT License](LICENSE). Adapted tasks are used under the licenses of their source benchmarks: Claw-Eval, WildClawBench, QwenClawBench, LiveClawBench, and PinchBench are MIT-licensed, and the TrajectoryRL ClawBench scenarios (tasks 8 and 9) are MIT-licensed. Applicable upstream copyright and license notices are preserved in [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES).
