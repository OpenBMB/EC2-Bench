"""Run a documented strategy against an external dataset."""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
ROOT = Path(__file__).resolve().parents[1]

def resolve_skills_dir(data_root: Path, repo_root: Path=ROOT) -> Path:
    """Return ``data_root/skills`` when present, else fall back to ``repo_root/skills``."""
    skills_dir = data_root / 'skills'
    if skills_dir.is_dir():
        return skills_dir
    return repo_root / 'skills'

def _resolve_model_ref(cli_val: str | None, env_var: str, provider: str, default_ref: str, *, has_custom_models_config: bool) -> str:
    """Resolve model reference: explicit CLI flag > env var > documented default."""
    if cli_val:
        return cli_val
    env_val = (os.environ.get(env_var) or '').strip()
    if env_val:
        if not has_custom_models_config and not env_val.startswith(f'{provider}/'):
            return f'{provider}/{env_val}'
        return env_val
    return default_ref

def main():
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env')
    strategies = json.loads((ROOT / 'configs/strategies.json').read_text())
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('strategy', choices=list(strategies))
    p.add_argument('--data-root', type=Path, help='External dataset containing tasks/, workspace/ and optional skills/')
    p.add_argument('--category', default='EC2Bench')
    p.add_argument('--query-router-table', type=Path)
    p.add_argument('--backend', choices=['openclaw', 'simple'], default='openclaw')
    p.add_argument('--runtime', choices=['docker', 'e2b', 'local'], default='docker')
    p.add_argument('--edge-model', default=None, help='Edge model ref (defaults to EDGE_MODEL env var or edge/Qwen/Qwen3.5-9B)')
    p.add_argument('--cloud-model', default=None, help='Cloud model ref (defaults to CLOUD_MODEL env var or cloud/GLM-5.3)')
    p.add_argument('--models-config', type=Path, default=None)
    p.add_argument('--warmup-seconds', type=float, default=0.0)
    p.add_argument('--repeat', type=int, default=3)
    p.add_argument('--parallel', type=int, default=1)
    p.add_argument('--limit', type=int, default=0)
    p.add_argument('--task-filter')
    p.add_argument('--output-dir', type=Path)
    p.add_argument('--mock', action='store_true', help='Use deterministic zero-cost mock LLM (--backend simple only)')
    p.add_argument('--dry-run', action='store_true')
    (a, extra) = p.parse_known_args()
    if a.repeat < 1 or a.parallel < 1 or a.limit < 0:
        p.error('repeat/parallel must be positive and limit nonnegative')
    if a.runtime == 'local' and a.backend != 'simple':
        p.error('--runtime local requires --backend simple')
    if a.mock and a.backend != 'simple':
        p.error('--mock requires --backend simple')
    s = strategies[a.strategy]
    has_custom_cfg = a.models_config is not None
    edge_model = _resolve_model_ref(a.edge_model, 'EDGE_MODEL', 'edge', 'edge/Qwen/Qwen3.5-9B', has_custom_models_config=has_custom_cfg)
    cloud_model = _resolve_model_ref(a.cloud_model, 'CLOUD_MODEL', 'cloud', 'cloud/GLM-5.3', has_custom_models_config=has_custom_cfg)
    models_cfg = a.models_config
    if models_cfg is None and (not a.mock) and (not os.environ.get('EDGE_BASE_URL') and not os.environ.get('CLOUD_BASE_URL')):
        models_cfg = ROOT / 'configs/models.example.json'
    cmd = [sys.executable, str(ROOT / 'eval/run_batch.py'), '--category', a.category, '--run-mode', s['run_mode'], '--backend', a.backend, '--runtime', a.runtime, '--warmup-seconds', str(a.warmup_seconds), '--repeat', str(a.repeat), '--parallel', str(a.parallel), '--output-dir', str((a.output_dir or ROOT / 'output' / a.strategy).resolve())]
    if models_cfg is not None:
        cmd += ['--models-config', str(models_cfg.resolve())]
    if a.strategy != 'cloud-only':
        cmd += ['--edge-model', edge_model]
    if a.strategy != 'local-only':
        cmd += ['--cloud-model', cloud_model]
    table = a.query_router_table or os.environ.get('QUERY_ROUTER_TABLE') or ROOT / 'configs/query_router_routes.json'
    if a.strategy == 'query-routing' and table:
        cmd += ['--query-router-table', str(Path(table).expanduser().resolve())]
    if a.limit:
        cmd += ['--limit', str(a.limit)]
    if a.task_filter:
        cmd += ['--task-filter', a.task_filter]
    if a.mock:
        cmd += ['--mock']
    cmd += extra
    if a.dry_run:
        print(shlex.join(cmd), flush=True)
        return
    if a.data_root is None:
        if a.mock and a.backend == 'simple':
            data_root = ROOT
        else:
            p.error('Supply --data-root PATH; this repository contains code only')
    else:
        data_root = a.data_root.expanduser().resolve()
    if not data_root.is_dir():
        p.error('External data root must be an existing directory')
    tasks_dir = data_root / 'tasks'
    if not tasks_dir.is_dir():
        tasks_dir = ROOT / 'tasks'
    if not tasks_dir.is_dir():
        p.error('Task definitions must be present in the repository or external data root')
    env = {**os.environ, 'EC2_DATA_ROOT': str(data_root), 'TASKS_SUBDIR': str(tasks_dir)}
    if a.strategy == 'per-step-routing':
        routing = json.loads((ROOT / 'configs/per_step_thresholds.json').read_text())
        top_k = str(routing['glimpse_top_k'])
        if not env.get('GLIMPSE_ENTROPY_THRESHOLD'):
            if env.get('GLIMPSE_TOP_K', top_k) != top_k:
                p.error('Set GLIMPSE_ENTROPY_THRESHOLD when overriding GLIMPSE_TOP_K')
            threshold = routing['entropy_thresholds'].get(edge_model.rsplit('/', 1)[-1])
            if threshold is None:
                if a.mock:
                    threshold = 2.0043
                else:
                    p.error('Set GLIMPSE_ENTROPY_THRESHOLD for this edge model')
            env['GLIMPSE_ENTROPY_THRESHOLD'] = str(threshold)
        env.setdefault('GLIMPSE_TOP_K', top_k)
    env.setdefault('ACEBENCH_SKILLS_PATH', str(resolve_skills_dir(data_root, ROOT)))
    print(shlex.join(cmd), flush=True)
    result = subprocess.run(cmd, cwd=ROOT, env=env)
    raise SystemExit(result.returncode)
if __name__ == '__main__':
    main()
