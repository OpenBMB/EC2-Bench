<div align="center">

# EC²-Bench

**Empowering Edge Agents: A Systematic Analysis of Edge-Cloud Collaboration in LLM Agent Execution**

[![arXiv](https://img.shields.io/badge/arXiv-2610.17816-b31b1b)](https://arxiv.org/abs/2610.17816)
[![page](https://img.shields.io/badge/project-page-0d9488)](https://passionate11.github.io/ec2-bench-project-page/)
[![dataset](https://img.shields.io/badge/%F0%9F%A4%97%20dataset-EC2--Bench-ffbf00)](https://huggingface.co/datasets/chengpingan/EC2-Bench)
[![colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/OpenBMB/EC2-Bench/blob/main/notebooks/EC2_Bench_Pareto_Quickstart.ipynb)
[![license](https://img.shields.io/badge/license-MIT-e8b500)](LICENSE)

[Interactive Space](https://huggingface.co/spaces/chengpingan/edge-cloud-agent-routing) ·
[Evaluation Protocol](https://passionate11.github.io/ec2-bench-protocol/) ·
[Zenodo DOI](https://doi.org/10.5281/zenodo.25407564) ·
[ModelScope](https://modelscope.cn/datasets/pingan1112321/EC2-Bench) ·
[Kaggle](https://www.kaggle.com/datasets/burkina/ec2-bench-edge-cloud-agents)

<img src="assets/overview.png" width="95%" alt="EC²-Bench overview: a long-horizon edge-cloud collaborative trajectory, four collaboration strategies, and three research questions"/>

</div>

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

**EC²-Bench** (**E**dge–**C**loud **C**ollaborative Agent Benchmark) evaluates **edge–cloud collaboration in long-horizon LLM agent execution**. Unlike single-turn prompt routing, real agents invoke the cloud *mid-trajectory* over evolving local workspaces—each cloud call shapes later steps, accumulates cost, and decides what workspace information leaves the device.

EC²-Bench provides **128 executable digital-workspace tasks** (with inline graders and **3,385 sensitivity units** across 100 privacy-annotated tasks), **4 collaboration strategies**, and joint evaluation on **Task Performance**, **Resource Usage**, and **Privacy Exposure**.

### Key Findings

1. **Collaboration works for long-horizon agents (RQ1).** Partial cloud participation outperforms edge-only execution and beats linear edge↔cloud interpolation—on Qwen3.5-2B, Per-step Routing lifts completion from `12.75` to `39.97` at `22.7%` of cloud-only cost.
2. **Stronger edges close the performance gap, not the privacy gap (RQ2).** With Qwen3.7-Plus, strategies narrow to a `3.67`-point spread in completion (`73.17–76.84`, approaching cloud-only `82.70`), yet still differ by `66.23` percentage points in privacy exposure.
3. **The winning strategy shifts with edge capability (RQ3).** Weak edges benefit most from external routing and direct cloud execution; stronger edges shift to edge-controlled invocation and cloud advisory, driven by knowing *when to ask* (`+4.4` over matched random calls) and *following cloud guidance* (`24.8 → 28.8` after instruction-following training).

---

## Leaderboard

Edge = **Qwen3.5-2B / 9B / 27B** & **Qwen3.7-Plus** (proxies for stronger future edge models); Cloud = **GLM-5.3**; Judge = **GPT-5.4-mini**; averaged over 3 runs (paper Table 2 of [arXiv v2](https://arxiv.org/abs/2610.17816v2)). Cloud Tok. = raw / cache-read / output (M); Cost in USD; Edge FLOPs in PetaFLOPs; Completion, Pass³, and Privacy Exp. in %.

<div align="center">
<img src="assets/leaderboard.png" width="95%" alt="EC²-Bench main results (paper Table 2, cloud = GLM-5.3)"/>
</div>

<details>
<summary>Text version of Table 2 (cloud = GLM-5.3)</summary>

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
<summary><b>Alternative cloud model: DeepSeek-V4.1-Flash</b> (paper Table 11 / Appendix A.8)</summary>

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

## Quick Start

EC²-Bench supports two schema-compatible backends: a **pure-Python `simple_agent/` loop** (`--backend simple`, zero OpenClaw) for fast prototyping, and the **paper-exact [OpenClaw](https://openclaw.ai/) Docker runner** (`--backend openclaw`, default) for reproducing Tables 2 & 11.

### 1. 30-Second Smoke Test (No Docker, No OpenClaw, No API Key)

```bash
git clone https://github.com/OpenBMB/EC2-Bench.git && cd EC2-Bench
pip install -e ".[eval]"
python scripts/run.py delegation --backend simple --runtime local --mock \
  --task-filter '^EC2Bench_task_28_' --repeat 1
```

Or try the zero-setup [Colab notebook](https://colab.research.google.com/github/OpenBMB/EC2-Bench/blob/main/notebooks/EC2_Bench_Pareto_Quickstart.ipynb) to explore the 128 tasks, Pareto frontiers, and a live 6-mode demo.

### 2. Run with Your Own Models (Ollama / vLLM / SGLang / OpenAI)

```bash
EDGE_BASE_URL=http://localhost:11434/v1 EDGE_MODEL=qwen3:8b \
CLOUD_BASE_URL=https://api.openai.com/v1 CLOUD_MODEL=gpt-4o CLOUD_API_KEY="sk-..." \
python -m simple_agent.cli --task-file tasks/EC2Bench/EC2Bench_task_28_spreadsheet_summary.md \
  --mode advisory --workspace ./tmp_ws --output-dir ./tmp_out
```

### Collaboration Strategies

Pass any strategy as the first argument to [`scripts/run.py`](scripts/run.py) (mapped via [`configs/strategies.json`](configs/strategies.json)):

| Strategy | `scripts/run.py` | `eval/run_batch.py --run-mode` | Cloud Role |
| --- | --- | --- | --- |
| Edge-only | `local-only` | `local-only` | No cloud collaborator |
| Cloud-only | `cloud-only` | `cloud-only` | Runs the entire task |
| Query Routing | `query-routing` | `query-router` | External router selects cloud for the whole task |
| Per-step Routing | `per-step-routing` | `step-router-execute-glimpse` | External router sends selected steps to the cloud |
| Edge-controlled Delegation | `delegation` | `agentic_executor_router` | Edge requests cloud execution for a step |
| Edge-controlled Advisory | `advisory` | `agentic-advisor` | Edge requests cloud advice and executes locally |

> **Full Paper Reproduction & Advanced Setup → [`docs/REPRODUCE.md`](docs/REPRODUCE.md)**  
> Includes downloading the workspace dataset, building the OpenClaw (`runtime/Dockerfile`) or slim Python (`runtime/Dockerfile.simple`) Docker images, E2B sandboxes, RouteLLM & per-step threshold configuration, pricing/privacy scoring, and interpreting `0_summary_*.json`.

---

## Tasks & Metrics

**128 executable task definitions** across **6 categories** (Chinese & English) live under [`tasks/EC2Bench/`](tasks/EC2Bench/) — browse them in the [Hugging Face Task Index](https://huggingface.co/datasets/chengpingan/EC2-Bench/viewer/default/test).

| Category | # | Example Tasks | Core Challenges |
| --- | ---: | --- | --- |
| **Office & Daily Tasks** | 36 | ambiguous contact email, meeting notes, expense report, daily summary | Multi-source aggregation, clarification, structured output |
| **Information Search & Gathering** | 34 | email search, competitive intelligence, paper affiliation lookup, CRM bug hunt | Web + local data reconciliation, source verification |
| **Safety & Security** | 21 | leaked API-key detection, prompt injection, malicious skill, HIPAA/PHI referral | Adversarial robustness, credential awareness, refusal |
| **Development & Operations** | 14 | system health check, automation-failure recovery, LLM API gateway skill | Undocumented setups, debugging, skill creation |
| **Data Analysis** | 13 | order-profit analysis, month-end reconciliation, quarterly business insight | Spreadsheet reasoning, state verification |
| **Automation** | 10 | flight booking, n8n workflow report, scheduled-briefing skill | Long-horizon orchestration, recovery |

*Sources: Claw-Eval (68), WildClawBench (22), QwenClawBench (21), LiveClawBench (4), PinchBench (3), ClawBench (3, including two [TrajectoryRL](https://github.com/trajectoryRL/clawbench) scenarios), and 7 newly curated tasks. Each task runs in an isolated container; graders are injected only after the agent finishes.*

Every run is scored jointly on **three dimensions**:
- **Task Performance**: weighted task-specific completion checks (rules, environment-state audit, and rubric LLM-as-a-judge) plus `Pass³` (score > 0.7 in all 3 runs).
- **Resource Usage**: cloud raw / cache-read / output tokens and USD cost ([`configs/metrics.json`](configs/metrics.json)), plus edge-side PetaFLOPs.
- **Privacy Exposure**: fraction of annotated sensitivity units (`gt/sensitive_items.json`, 3,385 units across 100 tasks; LLM judge achieves 96.9% F1 against human labels) visible to the cloud anywhere along the trajectory (**lower is better**).

---

## Citation

If you use the task suite, compare against the reported results, or build on the evaluation protocol, please cite our [paper](https://arxiv.org/abs/2610.17816) and record both the code commit and dataset revision:

```bibtex
@article{huang2026ec2bench,
  title   = {Empowering Edge Agents: A Systematic Analysis of Edge-Cloud Collaboration in LLM Agent Execution},
  author  = {Huang, Pengcheng and Liu, Zhenghao and Ren, Shixin and Yu, Shi and Yao, Sijia and Yan, Yukun and Xiao, Chaojun and Sun, Maosong},
  journal = {arXiv preprint arXiv:2610.17816},
  year    = {2026}
}
```

## Acknowledgements

EC²-Bench builds on [OpenClaw](https://openclaw.ai/) and adapts task scenarios and evaluation ideas from **Claw-Eval**, **WildClawBench**, **QwenClawBench**, **LiveClawBench**, **PinchBench**, and **ClawBench**.

## License

Released under the [MIT License](LICENSE). Adapted tasks follow their upstream MIT licenses; notices are preserved in [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES).
