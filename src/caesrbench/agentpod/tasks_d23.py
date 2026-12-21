"""D2.3 wiring for the agent-in-Pod runner.

Sources come from the kept, published C1 package
``.cache/harbor/d23-podharness-r13-prepare-v1/published`` (public case files,
development runtime and its warmup script). Resources follow the case's
``budget.json`` development stage. ``validate`` applies the existing D2.3
acceptance check to the host copy of ``/work/submission``: the same steps as
``D2ArtifactAdapter.validate_submission`` (bound validator sources must equal
the installed ones, then ``d2_reconstruction_submission.inspect_package``).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.instruction import OVERRIDE_SUBMIT, SUBMITTING

TASK_ID = 'D2.3'
REPO = Path(__file__).resolve().parents[3]
DEFAULT_PUBLISHED = REPO / '.cache/harbor/d23-podharness-r13-prepare-v1/published'
H100_SELECTOR = {'nvidia.com/gpu.product': 'NVIDIA-H100-80GB-HBM3'}
WARMUP_DIR = '/work/.wb-warmup'

PREFACE = """\
# How this session works

- Time: you have {minutes} minutes of active time ({seconds} seconds). The deadline is fixed when \
your session starts and is never extended; run `caesrbench-time` at any time to see it and the \
time remaining. One reminder line appears in a command's output about {remind_minutes} minutes \
before the deadline. At the deadline your processes are stopped.
- Workspace: /work is your writable working directory (HOME is /work/home, temporary files go \
to /work/tmp). Put the submission in /work/submission. Public task materials are read-only in \
/public; the runtime (Blender 4.5.3 in /opt/blender, Python packages, the \
`caesrbench-reconstruction` tool) is preinstalled and read-only. One H100 GPU is available.
- Network: there is no direct network access. The only reachable endpoint is the HTTPS proxy \
used by the agent itself for its model service; downloads and other hosts are refused.
{submitting}\
- The task text below mentions the trusted controller's notices and submit tool: in this \
session they are `caesrbench-time`, the reminder line, `caesrbench-submit` and `caesrbench-finish`.

This preface overrides anything in the task text below about periodic time notices, \
internet/documentation access, {override_submit}.

# Task

"""


@dataclass
class D23Task:
    published: Path = DEFAULT_PUBLISHED
    task_id: str = TASK_ID
    cpu: str = '8'
    memory: str = '64Gi'
    workspace_size: str = '64Gi'
    ephemeral_storage: str = '4Gi'
    gpu_count: int = 1
    node_selector: dict = field(default_factory=lambda: dict(H100_SELECTOR))
    warmup_timeout_sec: int = 1200
    layout: rl.RuntimeLayout | None = None

    # ------------------------------------------------------------------ sources
    @property
    def package_root(self) -> Path:
        return Path(self.published) / 'package'

    @property
    def runtime_root(self) -> Path:
        return Path(self.published) / 'runtime'

    @property
    def public_dir(self) -> Path:
        return self.package_root / 'cases' / self.task_id / 'public'

    def budget(self) -> dict:
        return json.loads((self.public_dir / 'budget.json').read_text())

    def prepare(self, host_dir: Path) -> list:
        """Write generated inputs under ``host_dir``; return the runtime mounts (runtime layout)."""
        host_dir = Path(host_dir)
        rl.prepare_host_files(self.task_id, self.runtime_root, host_dir)
        self.layout = rl.runtime_layout(self.task_id, package_root=self.package_root,
                                        runtime_root=self.runtime_root, host_dir=host_dir,
                                        verify=True)
        return list(self.layout.mounts)

    def materials_size(self) -> str:
        return f'{(self.layout.runtime_volume_mib if self.layout else 8192) + 1024}Mi'

    def pod_kwargs(self) -> dict:
        """Resources from budget.json (development stage) and the runtime layout."""
        res = self.budget()['stages']['development']['resources']
        assert int(res['cpu_limit']) == int(self.cpu) and res['memory_limit_mib'] == 65536
        assert res['gpu_count'] == self.gpu_count
        return dict(cpu=self.cpu, memory=self.memory, workspace_size=self.workspace_size,
                    ephemeral_storage=self.ephemeral_storage, gpu_count=self.gpu_count,
                    node_selector=dict(self.node_selector),
                    memory_mounts=dict(self.layout.memory_mounts),
                    container_env=dict(self.layout.container_env))

    def container_env(self) -> dict:
        """Non-secret agent environment (container spec; inherited by every exec)."""
        return dict(self.layout.env)

    # ------------------------------------------------------------------ instruction
    def instruction(self, seconds: float, remind_lead: float) -> str:
        task = (self.public_dir / 'TASK.md').read_text()
        return PREFACE.format(minutes=round(seconds / 60, 1), seconds=int(seconds),
                              remind_minutes=round(remind_lead / 60, 1), submitting=SUBMITTING,
                              override_submit=OVERRIDE_SUBMIT) + task

    # ------------------------------------------------------------------ warmup
    async def warmup(self, env, run_dir: Path) -> dict:
        """D2.3 development warmup (CUDA kernel compile into /work/cuda-cache) before the clock."""
        script = (self.runtime_root / 'stages/development/warmup_blender.py').read_bytes()
        await env.put_file_bytes(f'{WARMUP_DIR}/warmup_blender.py', script)
        cmd = (f'mkdir -p /work/cuda-cache && /opt/blender/blender --background --factory-startup '
               f'--disable-autoexec --python-exit-code 2 --python {WARMUP_DIR}/warmup_blender.py; '
               f'rc=$?; rm -rf {WARMUP_DIR}; exit $rc')
        res = await env.exec(cmd, cwd='/work', timeout_sec=self.warmup_timeout_sec)
        text = (res.stdout or '') + '\n--- stderr\n' + (res.stderr or '')
        (Path(run_dir) / 'warmup.log').write_text(text[-200000:])
        found = {}
        for line in (res.stdout or '').splitlines():
            m = re.match(r'(CAESRBENCH_[A-Z_]+)=(.*)$', line)
            if m:
                try:
                    found[m.group(1)] = json.loads(m.group(2))
                except ValueError:
                    found[m.group(1)] = m.group(2)[:500]
        gpu = found.get('CAESRBENCH_GPU_RESULT')
        if res.return_code != 0 or not isinstance(gpu, dict):
            raise RuntimeError(f'D2.3 warmup failed (rc={res.return_code}); see warmup.log')
        return {'rc': res.return_code, 'cold_render_seconds': gpu.get('cold_render_seconds'),
                'warm_render_seconds': gpu.get('warm_render_seconds'), 'blender': gpu.get('blender'),
                'devices': [d.get('name') for d in gpu.get('devices', []) if d.get('type') == 'CUDA']}

    # ------------------------------------------------------------------ acceptance
    def validate(self, path) -> tuple[bool, str]:
        """Existing D2.3 acceptance on the copied-out submission directory."""
        from caesrbench.harbor.tasks.d2 import VALIDATOR_FILES, file_hash
        from caesrbench.runtime import d2_reconstruction_submission as validator
        src = Path(validator.__file__).resolve().parents[1]           # .../src/caesrbench
        bound = self.package_root / 'runtime' / 'caesrbench'          # validator bound in the package
        for name in VALIDATOR_FILES:
            rel = Path(name).relative_to('src/caesrbench')
            if file_hash(src / rel) != file_hash(bound / rel):
                raise RuntimeError(f'installed D2 validator differs from the bound source: {rel}')
        try:
            result = validator.inspect_package(Path(path), self.task_id)
        except (ValueError, OSError, RecursionError) as exc:
            return False, str(exc)
        return True, f'D2.3 package accepted: {len(result["files"])} files'
