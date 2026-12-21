"""Build and verify the pinned agent-CLI bundles that the agent-in-Pod harness mounts read-only.

    python -m caesrbench.agentpod.cli_bundles build  [--agent claude --agent codex] [--root DIR]
    python -m caesrbench.agentpod.cli_bundles verify [--agent ...] [--root DIR]
    python -m caesrbench.agentpod.cli_bundles list

``verify`` without ``--agent`` checks every bundle that was built (an agent not built is listed as
``not_built``) and fails when none was built or a built one differs from its pin; with ``--agent``
the named bundles must exist.

Run ``build`` once, before any agent run; a run only verifies (it never downloads). Each agent's
release is pinned in ``cli_pins.json`` (next to this file): the official npm tarball URL, its
size, sha256 and npm ``sha512`` integrity, and the sha256, size and mode of every file of the
resulting bundle. ``build`` downloads the tarball (standard ``HTTPS_PROXY`` settings apply) into
``<root>/.download/``, checks size, sha256 and integrity, extracts only the regular files the pin
lists (no links, no absolute or ``..`` paths) into ``<root>/<bundle>.partial``, checks every file
against the pin, writes ``bundle.json`` (schema ``caesrbench-agentpod-cli-bundle-v1``, the layout
:func:`caesrbench.agentpod.runner.verify_bundle` checks inside the agent container) and renames
the directory into place. Nothing downloaded is executed. The tarball is removed afterwards unless
``--keep-download``.

A pin has either one ``source`` with a top-level ``layout`` (every member of the tarball must be
placed), or a list ``sources`` (several official downloads: npm tarballs, kind ``npm``, or a
release archive with a published SHA-256, kind ``archive``), each with its own ``layout``; a source
with ``"only": true`` takes just the members its layout names and skips every other member (of
any type) unread. ``generated`` maps a bundle path to the exact text of a small file the builder
writes itself (a launcher script); it is pinned like every other file.

Root: ``--root``, else ``$CAESRBENCH_AGENTPOD_BUNDLE_ROOT``, else :func:`routes.bundle_root` (the
same default a run uses). The bundle of agent ``a`` lands at ``<root>/<pins[a].bundle>``, the
path :data:`routes.ROUTES` reads. The test-only ``stub`` CLI has no pin: each stub run builds its
bundle from this repository (:func:`routes.build_stub_bundle`).

Standard library only (``routes`` is imported only for the default root).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shutil
import sys
import tarfile
import urllib.request
from pathlib import Path, PurePosixPath

MODULE = 'caesrbench.agentpod.cli_bundles'      # for the hints (``__name__`` is ``__main__`` under -m)
PINS_FILE = Path(__file__).resolve().parent / 'cli_pins.json'
BUNDLE_SCHEMA = 'caesrbench-agentpod-cli-bundle-v1'
PINS_SCHEMA = 'caesrbench-agentpod-cli-pins-v1'
DOWNLOAD_DIR = '.download'
MAX_TARBALL_BYTES = 1 << 30                        # refuse anything larger than 1 GiB
CHUNK = 1 << 20


class BundleError(RuntimeError):
    pass


def load_pins(path: Path = PINS_FILE) -> dict:
    data = json.loads(Path(path).read_text())
    if data.get('schema') != PINS_SCHEMA:
        raise BundleError(f'{path}: not a {PINS_SCHEMA} file')
    return data['agents']


def default_root() -> Path:
    env = os.environ.get('CAESRBENCH_AGENTPOD_BUNDLE_ROOT')
    if env:
        return Path(env)
    from caesrbench.agentpod import routes
    return routes.bundle_root()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(CHUNK), b''):
            h.update(b)
    return h.hexdigest()


def _hashes(path: Path) -> tuple[str, str, int]:
    h256, h512, n = hashlib.sha256(), hashlib.sha512(), 0
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(CHUNK), b''):
            h256.update(b)
            h512.update(b)
            n += len(b)
    return h256.hexdigest(), 'sha512-' + base64.b64encode(h512.digest()).decode(), n


def pin_sources(pin: dict) -> list:
    """``[(source, layout, only)]`` of a pin (one ``source`` + ``layout``, or ``sources``)."""
    if 'sources' in pin:
        return [(s, s['layout'], bool(s.get('only'))) for s in pin['sources']]
    return [(pin['source'], pin['layout'], False)]


def manifest_for(name: str, pin: dict) -> dict:
    """The ``bundle.json`` the pin implies (deterministic: its sha256 is fixed by the pin)."""
    srcs = [dict(s) for s, _, _ in pin_sources(pin)]
    return {'schema': BUNDLE_SCHEMA, 'name': name, 'version': pin['version'], 'entry': pin['entry'],
            'sources': srcs, 'files': {rel: {'sha256': m['sha256'], 'mode': m['mode'], 'size': m['size']}
                                        for rel, m in sorted(pin['files'].items())},
            'built_by': 'caesrbench.agentpod.cli_bundles'}


def manifest_bytes(manifest: dict) -> bytes:
    return (json.dumps(manifest, indent=1, sort_keys=True) + '\n').encode()


def place(member: str, layout) -> str | None:
    """Bundle-relative path of tarball member ``member`` under the pin's ``layout`` (first match)."""
    for src, dst in layout:
        if src.endswith('/'):
            if member.startswith(src):
                return dst + member[len(src):]
        elif member == src:
            return dst
    return None


def _safe_rel(rel: str) -> bool:
    p = PurePosixPath(rel)
    return bool(rel) and not p.is_absolute() and '..' not in p.parts and '' not in rel.split('/')


def verify_dir(bundle: Path, name: str, pin: dict) -> dict:
    """Host-side check of an existing bundle against its pin: ``bundle.json`` equal to
    :func:`manifest_for`, every pinned file present with its sha256 and mode, no other file, no
    symlink. Returns ``{'ok', 'problems', 'files', 'bundle_json_sha256'}``."""
    bundle = Path(bundle)
    problems: list[str] = []
    want = manifest_for(name, pin)
    mpath = bundle / 'bundle.json'
    if bundle.is_symlink() or not bundle.is_dir():
        return {'ok': False, 'problems': [f'{bundle}: no bundle directory (run: python -m '
                                          f'{MODULE} build --agent {name})'], 'files': 0}
    try:
        got = json.loads(mpath.read_text())
    except (OSError, ValueError) as exc:
        got = None
        problems.append(f'bundle.json unreadable ({type(exc).__name__})')
    if got is not None and got != want:
        problems.append('bundle.json differs from the pin')
    seen = set()
    for p in sorted(bundle.rglob('*')):
        rel = p.relative_to(bundle).as_posix()
        if p.is_symlink():
            problems.append(f'{rel}: symlink')
        elif p.is_file() and rel != 'bundle.json':
            seen.add(rel)
            if rel not in pin['files']:
                problems.append(f'{rel}: not in the pin')
    for rel, meta in sorted(pin['files'].items()):
        p = bundle / rel
        if rel not in seen:
            problems.append(f'{rel}: missing')
            continue
        if sha256_file(p) != meta['sha256']:
            problems.append(f'{rel}: sha256 mismatch')
        if meta['mode'] == '0o755' and not os.access(p, os.X_OK):
            problems.append(f'{rel}: not executable')
    return {'ok': not problems, 'problems': problems[:20], 'files': len(seen),
            'bundle_json_sha256': sha256_file(mpath) if mpath.is_file() else None}


def _download(url: str, dest: Path, limit: int) -> None:
    tmp = dest.with_name(dest.name + '.part')
    req = urllib.request.Request(url, headers={'User-Agent': 'agent-cli-bundle-builder'})
    n = 0
    with urllib.request.urlopen(req, timeout=300) as resp, open(tmp, 'wb') as f:
        for b in iter(lambda: resp.read(CHUNK), b''):
            n += len(b)
            if n > limit:
                raise BundleError(f'{url}: larger than {limit} bytes')
            f.write(b)
    os.replace(tmp, dest)


def _fetch_checked(name: str, src: dict, dl: Path, tarball: Path | None, log) -> Path:
    """The verified local copy of one source (downloaded into ``dl`` unless ``tarball`` is given)."""
    kind = src.get('kind')
    if kind not in ('npm', 'archive'):
        raise BundleError(f'{name}: unsupported source kind {kind!r}')
    if kind == 'npm' and not src.get('npm_integrity'):
        raise BundleError(f'{name}: npm source {src["tarball"]} has no npm_integrity')
    tgz = Path(tarball) if tarball is not None else dl / Path(src['tarball']).name
    if tarball is None and not tgz.is_file():
        log(f'{name}: downloading {src["tarball"]} ({src["bytes"]} bytes)')
        _download(src['tarball'], tgz, min(MAX_TARBALL_BYTES, int(src['bytes']) + 1))
    sha, integrity, size = _hashes(tgz)
    if (sha, size) != (src['sha256'], int(src['bytes'])) or src.get('npm_integrity', integrity) != integrity:
        raise BundleError(f'{name}: {tgz.name} does not match the pin (sha256 {sha[:12]}, {size} bytes)')
    return tgz


def _extract(name: str, tgz: Path, layout, only: bool, pin: dict, part: Path, placed: set) -> None:
    with tarfile.open(tgz, 'r:*') as tf:
        for m in tf:
            rel = place(m.name, layout)
            if only and rel is None:
                continue                    # a member this source's layout does not name: skipped
            if not m.isfile():
                if m.isdir():
                    continue
                raise BundleError(f'{name}: tarball member {m.name!r} is not a regular file')
            if (rel is None or not _safe_rel(rel) or rel not in pin['files'] or rel in placed
                    or rel in pin.get('generated', {})):
                raise BundleError(f'{name}: tarball member {m.name!r} is not in the pin')
            out = part / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            f = tf.extractfile(m)
            h = hashlib.sha256()
            with open(out, 'wb') as w:
                for b in iter(lambda: f.read(CHUNK), b''):
                    h.update(b)
                    w.write(b)
            meta = pin['files'][rel]
            if h.hexdigest() != meta['sha256']:
                raise BundleError(f'{name}: {rel} sha256 differs from the pin')
            os.chmod(out, 0o755 if meta['mode'] == '0o755' else 0o644)
            placed.add(rel)


def build(name: str, pin: dict, root: Path, *, keep_download: bool = False, tarball: Path | None = None,
          tarballs: dict | None = None, log=print) -> Path:
    """Build (or re-check) the bundle of ``name`` under ``root``; returns its directory.

    ``tarball``: an already downloaded copy of a one-source pin's tarball; ``tarballs``: already
    downloaded copies by tarball file name (any pin). Both are checked against the pin."""
    root = Path(root)
    dest = root / pin['bundle']
    if dest.exists():
        res = verify_dir(dest, name, pin)
        if res['ok']:
            log(f'{name}: {dest} already present and verified ({res["files"]} files)')
            return dest
        raise BundleError(f'{dest} exists but does not match the pin: {res["problems"][:5]}; '
                          'move it away and build again')
    sources = pin_sources(pin)
    if tarball is not None and len(sources) != 1:
        raise BundleError(f'{name}: the pin has {len(sources)} sources; give them by file name (tarballs)')
    given = {k: Path(v) for k, v in (tarballs or {}).items()}
    dl = root / DOWNLOAD_DIR
    dl.mkdir(parents=True, exist_ok=True)
    local = []
    for src, layout, only in sources:
        fname = Path(src['tarball']).name
        mine = tarball if tarball is not None else given.get(fname)
        local.append((_fetch_checked(name, src, dl, mine, log), layout, only, mine is not None))
    part = dest.with_name(dest.name + '.partial')
    if part.exists():
        shutil.rmtree(part)
    part.mkdir(parents=True)
    placed: set = set()
    for tgz, layout, only, _ in local:
        _extract(name, tgz, layout, only, pin, part, placed)
    for rel, text in sorted(pin.get('generated', {}).items()):
        meta = pin['files'].get(rel)
        data = text.encode()
        if meta is None or not _safe_rel(rel) or rel in placed or hashlib.sha256(data).hexdigest() != meta['sha256']:
            raise BundleError(f'{name}: generated file {rel} does not match the pin')
        out = part / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        os.chmod(out, 0o755 if meta['mode'] == '0o755' else 0o644)
        placed.add(rel)
    missing = sorted(set(pin['files']) - placed)
    if missing:
        raise BundleError(f'{name}: tarball lacks pinned files {missing[:5]}')
    (part / 'bundle.json').write_bytes(manifest_bytes(manifest_for(name, pin)))
    for d in [part, *(p for p in part.rglob('*') if p.is_dir())]:
        os.chmod(d, 0o755)
    res = verify_dir(part, name, pin)
    if not res['ok']:
        raise BundleError(f'{name}: built bundle fails verification: {res["problems"][:5]}')
    os.replace(part, dest)
    if not keep_download:
        for tgz, _, _, was_given in local:
            if not was_given and tgz.is_file():
                tgz.unlink()
    log(f'{name}: built {dest} ({len(placed)} files, bundle.json sha256 {res["bundle_json_sha256"][:12]})')
    return dest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('action', choices=('build', 'verify', 'list'))
    ap.add_argument('--agent', action='append', default=None,
                    help='agent to build/verify (repeatable; default: every pinned agent)')
    ap.add_argument('--root', type=Path, default=None, help='bundle root (default: the run default)')
    ap.add_argument('--keep-download', action='store_true', help='keep the verified tarball in <root>/.download')
    ap.add_argument('--tarball', type=Path, action='append', default=None,
                    help='use this already downloaded tarball (one --agent only; repeatable for a pin with '
                         'several sources, matched by file name); it is checked against the pin')
    args = ap.parse_args(argv)
    pins = load_pins()
    if args.action == 'list':
        for n, p in sorted(pins.items()):
            srcs = pin_sources(p)
            main_src = srcs[0][0]
            more = f' (+{len(srcs) - 1} more sources)' if len(srcs) > 1 else ''
            print(f'{n:8s} {p["version"]:10s} {main_src["package"]}@{main_src["version"]}{more} -> {p["bundle"]}')
        return 0
    names = args.agent or sorted(pins)
    unknown = [n for n in names if n not in pins]
    if unknown:
        ap.error(f'no pin for {unknown}; pinned: {sorted(pins)}')
    if args.tarball is not None and len(names) != 1:
        ap.error('--tarball needs exactly one --agent')
    root = args.root or default_root()
    rc = 0
    checked = 0
    for n in names:
        try:
            if args.action == 'build':
                tb = args.tarball or []
                if len(pin_sources(pins[n])) == 1 and len(tb) <= 1:
                    build(n, pins[n], root, keep_download=args.keep_download, tarball=tb[0] if tb else None)
                else:
                    build(n, pins[n], root, keep_download=args.keep_download,
                          tarballs={p.name: p for p in tb})
            else:
                bundle = root / pins[n]['bundle']
                if args.agent is None and not bundle.exists() and not bundle.is_symlink():
                    # verify without --agent checks the bundles that were built (e.g. only claude)
                    print(json.dumps({'agent': n, 'bundle': str(bundle), 'ok': None, 'status': 'not_built',
                                      'hint': f'python -m {MODULE} build --agent {n}'}, sort_keys=True))
                    continue
                res = verify_dir(bundle, n, pins[n])
                checked += 1
                print(json.dumps({'agent': n, 'bundle': str(bundle), **res}, sort_keys=True))
                rc = rc or (0 if res['ok'] else 1)
        except (BundleError, OSError) as exc:
            print(f'{n}: {exc}', file=sys.stderr)
            rc = 1
    if args.action == 'verify' and args.agent is None and checked == 0:
        print(f'no CLI bundle under {root} (run: python -m {MODULE} build)', file=sys.stderr)
        rc = 1
    return rc


if __name__ == '__main__':
    sys.exit(main())
