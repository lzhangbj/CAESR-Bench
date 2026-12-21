"""Task description for the agent-in-Pod harness: plain data plus a few callbacks.

One file per task family (``tasks/d2.py`` ...) exposes ``TASKS: dict[str, Callable[[], TaskSpec]]``;
:mod:`registry` finds it by task id; :mod:`caesrbench.agentpod.run` and
:mod:`caesrbench.agentpod.evaluate` run any task by id.

Materials reuse :class:`runtime_layout.Source` (``dir``: regular files only; ``tree``: files,
directories and symlinks with modes kept; ``tar.xz``; ``wheel``) and become one
:class:`runtime_layout.Mount` each (a subdirectory of the Pod's materials volume, mounted
read-only). Nothing here copies data; :meth:`TaskSpec.check` only reads and hashes.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from caesrbench.agentpod import submit_checks
from caesrbench.agentpod.runtime_layout import Mount, Source

H100_SELECTOR = {'nvidia.com/gpu.product': 'NVIDIA-H100-80GB-HBM3'}
SOURCE_KINDS = ('dir', 'tree', 'tar.xz', 'wheel')
_NAME = re.compile(r'[a-z0-9][a-z0-9._-]{0,62}')
_QTY = re.compile(r'[0-9]+(Mi|Gi)')


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def mount_name(target: str) -> str:
    """Default materials-volume subdirectory for a container path (``/stage/models`` -> ``stage-models``)."""
    name = re.sub(r'[^a-z0-9._-]+', '-', target.strip('/').lower()).strip('-.')[:63]
    if not _NAME.fullmatch(name or ''):
        raise ValueError(f'cannot derive a mount name from {target!r}')
    return name


@dataclass(frozen=True)
class Material:
    """Read-only content at one container path.

    ``sources``: host inputs (:class:`runtime_layout.Source`), delivered in order into the
    same subdirectory. ``manifest``: optional sha256 manifest -- for one ``dir``/``tree``
    source a dict ``{relative path: sha256}`` or the path of a JSON file holding one
    (``{"files": {...}}`` also accepted); for an archive/wheel source the sha256 string.
    ``overrides``: ``{relative path: host file}`` replacing (or adding) single files after
    the base sources; the run records base and override hashes. ``aliases``: further
    container paths showing the same content."""
    target: str
    sources: tuple
    name: str = ''
    read_only: bool = True
    aliases: tuple = ()
    manifest: object = None
    overrides: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.target.startswith('/') or '..' in self.target.split('/'):
            raise ValueError(f'bad container path {self.target!r}')
        if not self.read_only:
            raise ValueError(f'{self.target}: materials are read-only (writable space is /work)')
        object.__setattr__(self, 'sources', tuple(self.sources))
        if not self.sources and not self.overrides:
            raise ValueError(f'{self.target}: no sources')
        for s in self.sources:
            if not isinstance(s, Source) or s.kind not in SOURCE_KINDS:
                raise ValueError(f'{self.target}: source must be a runtime_layout.Source of kind {SOURCE_KINDS}')
        if not self.name:
            object.__setattr__(self, 'name', mount_name(self.target))
        if not _NAME.fullmatch(self.name):
            raise ValueError(f'bad mount name {self.name!r}')
        for rel in self.overrides:
            parts = rel.split('/')
            if rel.startswith('/') or any(p in ('', '.', '..') for p in parts):
                raise ValueError(f'bad override path {rel!r}')

    @classmethod
    def dir(cls, source, target: str, *, kind: str = 'dir', name: str = '', manifest=None,
            overrides=None, aliases=()) -> 'Material':
        """One host directory (``kind='tree'`` keeps symlinks and modes) at ``target``."""
        return cls(target, (Source(kind, Path(source)),), name=name, manifest=manifest,
                   overrides=dict(overrides or {}), aliases=tuple(aliases))

    @classmethod
    def from_mount(cls, mount: Mount, *, manifest=None, overrides=None) -> 'Material':
        return cls(mount.target, mount.sources, name=mount.name, read_only=mount.read_only,
                   aliases=mount.aliases, manifest=manifest, overrides=dict(overrides or {}))

    # ------------------------------------------------------------------ run time
    def mount(self, host_dir=None) -> Mount:
        """The runtime Mount. With ``overrides``, the replacement files are staged (small
        copies) under ``host_dir/overrides/<name>`` and delivered after the base sources."""
        sources = self.sources
        if self.overrides:
            if host_dir is None:
                raise ValueError(f'{self.target}: overrides need a host staging directory')
            stage = Path(host_dir) / 'overrides' / self.name
            if stage.exists():
                shutil.rmtree(stage)
            for rel, src in sorted(self.overrides.items()):
                (stage / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, stage / rel)
                if Path(src).stat().st_mode & 0o111:
                    (stage / rel).chmod(0o755)
            sources = (*sources, Source('dir', stage))
        return Mount(self.name, self.target, True, tuple(sources), tuple(self.aliases))

    def override_record(self) -> dict:
        """``{relative path: {base_sha256 (or None when added), override_sha256, source}}``."""
        out = {}
        base = [s.path for s in self.sources if s.kind in ('dir', 'tree')]
        for rel, src in sorted(self.overrides.items()):
            b = next((Path(d) / rel for d in reversed(base) if (Path(d) / rel).is_file()), None)
            out[rel] = {'base_sha256': sha256_file(b) if b else None, 'override_sha256': sha256_file(src),
                        'override_source': str(src)}
        return out

    def _manifest_dict(self):
        m = self.manifest
        if m is None or isinstance(m, (dict, str)):
            return m
        data = json.loads(Path(m).read_text())
        if isinstance(data, dict) and isinstance(data.get('files'), dict):
            data = data['files']
        return {k: (v['sha256'] if isinstance(v, dict) else v) for k, v in data.items()}

    def check(self) -> list[str]:
        """Problems (empty: fine). Sources exist; manifest hashes match; overrides exist."""
        bad = []
        for s in self.sources:
            p = Path(s.path)
            if s.kind in ('dir', 'tree'):
                if not p.is_dir():
                    bad.append(f'{self.target}: source directory missing: {p}')
            elif not p.is_file():
                bad.append(f'{self.target}: source file missing: {p}')
        for rel, src in self.overrides.items():
            if not Path(src).is_file():
                bad.append(f'{self.target}: override {rel} missing: {src}')
        if bad or self.manifest is None:
            return bad
        try:
            m = self._manifest_dict()
        except (OSError, ValueError) as exc:
            return [f'{self.target}: manifest unreadable: {exc}']
        if isinstance(m, str):
            if len(self.sources) != 1 or self.sources[0].kind in ('dir', 'tree'):
                return [f'{self.target}: a sha256 string manifest needs exactly one file source']
            if sha256_file(self.sources[0].path) != m:
                bad.append(f'{self.target}: sha256 mismatch for {self.sources[0].path}')
            return bad
        roots = [Path(s.path) for s in self.sources if s.kind in ('dir', 'tree')]
        if len(roots) != 1 and any(not Path(k).is_absolute() for k in m):
            return [f'{self.target}: relative manifest entries need exactly one directory source']
        for rel, digest in sorted(m.items()):
            p = Path(rel) if Path(rel).is_absolute() else roots[0] / rel
            if not p.is_file():
                bad.append(f'{self.target}: {rel} missing')
            elif sha256_file(p) != digest:
                bad.append(f'{self.target}: {rel} sha256 mismatch')
        return bad


@dataclass(frozen=True)
class Resources:
    """One Pod's resources. ``gpu`` whole GPUs (H100 node selector unless ``node_selector``
    is given). ``materials_size`` is the materials volume (``'9216Mi'``/``'12Gi'``); ``None``
    lets the harness size it from the directory sources (required for archives/wheels)."""
    cpu: str = '4'
    memory: str = '16Gi'
    workspace: str = '16Gi'
    ephemeral_storage: str = '4Gi'
    gpu: int = 0
    node_selector: dict | None = None
    memory_mounts: dict = field(default_factory=lambda: {'/dev/shm': 1024})
    container_env: dict = field(default_factory=dict)
    materials_size: str | None = None

    def __post_init__(self):
        for k in ('memory', 'workspace', 'ephemeral_storage'):
            if not _QTY.fullmatch(str(getattr(self, k))):
                raise ValueError(f'{k} must look like 64Gi or 512Mi')
        if self.materials_size is not None and not _QTY.fullmatch(self.materials_size):
            raise ValueError('materials_size must look like 12Gi or 9216Mi')
        if not 0 <= int(self.gpu) <= 8:
            raise ValueError('gpu out of range')

    def pod_kwargs(self) -> dict:
        """Keyword arguments of :func:`podspec.build_agent_pod`."""
        sel = self.node_selector if self.node_selector is not None else (H100_SELECTOR if self.gpu else None)
        return dict(cpu=str(self.cpu), memory=self.memory, workspace_size=self.workspace,
                    ephemeral_storage=self.ephemeral_storage, gpu_count=int(self.gpu),
                    node_selector=dict(sel) if sel else None, memory_mounts=dict(self.memory_mounts),
                    container_env=dict(self.container_env))


def _no_companions(run_ctx) -> list:
    return []


@dataclass
class TaskSpec:
    """Everything the generic entry points need for one task.

    task_id            e.g. ``'D2.3'``
    materials          development materials (:class:`Material`), read-only in the agent Pod
    env                agent process environment (container env; PATH, PYTHONPATH, ...)
    instruction_path   task text (one file or several, concatenated); the common preface is
                       added by :mod:`caesrbench.agentpod.instruction`
    runtime_note       the task's sentence(s) for the preface: what is installed, GPUs, services
    dev_resources      :class:`Resources` of the development (agent) Pod
    warmup_argv        run in the agent Pod before the clock (None: no warmup); non-zero exit
                       stops the run; lines ``CAESRBENCH_X=json`` / ``WB_X=json`` are recorded
    warmup_files       ``{name: host file}`` put at ``/work/.wb-warmup/<name>`` for the warmup
                       and removed afterwards
    warmup_timeout_sec
    warmup_retries     (default 0) after a failed warmup (non-zero exit, time limit, or the
                       command could not be run) the agent Pod is rebuilt on another node and
                       the warmup run again, at most this many times, before the clock
                       (:mod:`caesrbench.agentpod.runner`); evidence ``run.json`` ``warmup_attempts``
    dev_seconds        default agent budget (3600)
    validate           ``validate(path) -> (ok, reason)`` on the host copy of /work/submission;
                       may be None when ``has_submission`` is False. A validator with a second
                       required positional parameter is called ``validate(path, info)``;
                       ``info['skipped']`` lists what the copy left out (symbolic links,
                       hard-link copies, special files inside /work/submission, never copied),
                       ``info['files']`` and ``info['bytes']`` what was copied
    reject_skipped     True: a submission with any such left-out entry is rejected (with the
                       names) without calling ``validate``; default False (they are only left out)
    has_submission     False: the task has no submission (e.g. a live episode scored by its
                       simulator): ``caesrbench-submit`` is answered NO SUBMISSION, nothing is
                       copied out or submitted automatically, the preface and reminder say so
    evaluation         object with ``async evaluate(submission_dir, run_dir, *, cases=None,
                       order_id=..., kube=None) -> dict`` (``ok``, ``cleanup_all_gone``, ``score``),
                       or None while the task has no new evaluation
    companions         ``companions(run_ctx) -> list`` of trusted Pods next to the agent
                       (``runner`` companion contract); ``run_ctx`` has ``run_dir``, ``seconds``
    prepare_materials  ``prepare_materials(host_dir) -> list[Material]``: generated development
                       inputs written under ``host_dir`` (e.g. libraries unpacked from .deb);
                       called once per run after :meth:`check`
    submission_python opt-in Python syntax gate: ``None`` (default: off, verdicts as
                       before) or ``{'interpreter': '/abs/path/python3', 'files': ['**/*.py'],
                       'warn_files': []}`` (optional ``mandatory`` True, ``timeout_sec`` 120,
                       ``max_files`` 20000 over both sets, ``max_file_bytes`` 4 MiB). At every
                       submission the controller compiles the matching files of /work/submission in
                       the agent container with that interpreter, called by its absolute path (never
                       imports or runs them, writes nothing). A file matching ``files`` that does not
                       compile rejects the submission with file and line; one matching only
                       ``warn_files`` is listed as a WARNING after the verdict. Patterns are relative
                       to /work/submission: ``*.py`` top level only, ``**/*.py`` the whole tree,
                       ``estimator.py`` that file. Declare it only when the evaluation loads or runs
                       Python from the submission; the interpreter must be the runtime's (a read-only
                       path) with the evaluation's Python version. The instruction then tells the
                       agent about the check and ``caesrbench-check``
    submission_check opt-in hook(s): ``None``, one command (``{'argv': [...], 'name':
                       'build', 'timeout_sec': 180, 'tail_lines': 20}`` or just the argv list) or a
                       list of commands run in order, in the agent container (cwd /work), at every
                       submission after the format validation and the syntax gate; the first command
                       with a non-zero exit (or over its time limit) rejects the submission as
                       ``<name> check failed (exit N): <last lines of its output>``. Time per command
                       is recorded. A command must not change /work/submission
    keep_submission_bytecode
 default False: ``__pycache__`` and ``*.pyc``/``*.pyo`` are left out
                       of every taken copy and reported (``dropped_bytecode``, ``ignored N bytecode
                       file(s)``). True: nothing is dropped (e.g. a submission sealed by its own
                       manifest that lists every file)
    keep_all_submissions
                       default True: every submission copy
                       (accepted, superseded, rejected) stays on the host under
                       ``submissions/NN-<mode>/``. False: only the latest accepted copy is kept
    notes              free text for people (status, what is not yet run)
    """
    task_id: str
    materials: list
    env: dict
    instruction_path: object
    validate: Callable | None
    dev_resources: Resources = field(default_factory=Resources)
    runtime_note: str = ''
    warmup_argv: list | None = None
    warmup_files: dict = field(default_factory=dict)
    warmup_timeout_sec: int = 1200
    warmup_retries: int = 0
    dev_seconds: int = 3600
    evaluation: object = None
    companions: Callable = _no_companions
    prepare_materials: Callable | None = None
    notes: str = ''
    has_submission: bool = True
    reject_skipped: bool = False
    submission_python: dict | None = None
    submission_check: object = None
    keep_submission_bytecode: bool = False
    keep_all_submissions: bool = True

    def __post_init__(self):
        if not re.fullmatch(r'D[0-9]+\.[0-9]+', self.task_id):
            raise ValueError(f'bad task id {self.task_id!r}')
        self.materials = list(self.materials)
        for m in self.materials:
            if not isinstance(m, Material):
                raise TypeError('materials must be Material objects')
        targets = [t for m in self.materials for t in (m.target, *m.aliases)]
        if len(set(targets)) != len(targets):
            raise ValueError('two materials share a container path')
        names = [m.name for m in self.materials]
        if len(set(names)) != len(names):
            raise ValueError('two materials share a mount name')
        if self.warmup_argv is not None and (not self.warmup_argv or
                                             not all(isinstance(a, str) for a in self.warmup_argv)):
            raise ValueError('warmup_argv must be a non-empty list of strings or None')
        if not (isinstance(self.warmup_retries, int) and not isinstance(self.warmup_retries, bool)
                and 0 <= self.warmup_retries <= 5):
            raise ValueError('warmup_retries must be an int from 0 to 5')
        for n in self.warmup_files:
            if '/' in n or n in ('', '.', '..'):
                raise ValueError(f'bad warmup file name {n!r}')
        if not isinstance(self.has_submission, bool):
            raise TypeError('has_submission must be a bool')
        self.submission_python = submit_checks.normalize_python(self.submission_python)
        self.submission_check = submit_checks.normalize_check(self.submission_check)
        if not isinstance(self.keep_submission_bytecode, bool):
            raise TypeError('keep_submission_bytecode must be a bool')
        if not isinstance(self.keep_all_submissions, bool):
            raise TypeError('keep_all_submissions must be a bool')
        if not self.has_submission and (self.submission_python or self.submission_check):
            raise ValueError('submission_python/submission_check need a task with a submission')
        if not callable(self.companions):
            raise TypeError('companions must be callable')
        if not callable(self.validate) and not (self.validate is None and not self.has_submission):
            raise TypeError('validate must be callable (None only when has_submission is False)')
        if self.evaluation is not None and not callable(getattr(self.evaluation, 'evaluate', None)):
            raise TypeError('evaluation must have an evaluate() coroutine method')
        if not (60 <= int(self.dev_seconds) <= 6 * 3600):
            raise ValueError('dev_seconds out of range')
        for k, v in self.env.items():
            if re.search(r'KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL', k, re.I):
                raise ValueError(f'env {k} looks like a secret; tasks never carry secrets')

    @property
    def instruction_paths(self) -> list[Path]:
        p = self.instruction_path
        return [Path(x) for x in (p if isinstance(p, (list, tuple)) else [p])]

    def check(self) -> dict:
        """Verify sources exist and manifests match (reads and hashes only, never copies)."""
        problems = []
        for p in self.instruction_paths:
            if not p.is_file():
                problems.append(f'instruction file missing: {p}')
        for name, p in self.warmup_files.items():
            if not Path(p).is_file():
                problems.append(f'warmup file {name} missing: {p}')
        for m in self.materials:
            problems += m.check()
        overrides = {m.target: m.override_record() for m in self.materials if m.overrides} if not problems else {}
        return {'ok': not problems, 'problems': problems, 'overrides': overrides}
