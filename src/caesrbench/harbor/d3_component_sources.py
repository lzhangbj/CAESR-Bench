"""Derive explicit D3.2 worker ABIs from exactly pinned component bytes.

This is a build-time transformation, never an import hook or a monkeypatch.
Returned files belong in a new installation; frozen source is not written.
"""
import difflib
import hashlib
from pathlib import Path

from .schema import ContractError

ORIGINAL = {
    'domains/construction_worker.py': '4985f58d845d52b9d0fc2e1a979a3a6e3735f0e237dcd83828a4ce24920feec6',
    'domains/construction_reference_worker.py': 'ef706575d8d705b36e6e57d7e72ae9fc19edaa580a8b5b9f3ef740f899cd5e02',
    'domains/construction_artifact.py': 'f3aeb3745afd4de5073464132af99bb8180f210a39ffaa74d6f21ab6a6bd9974',
}


def _once(text, old, new):
    if text.count(old) != 1:
        raise ContractError('Pinned component source boundary differs')
    return text.replace(old, new)


def derive_component_sources(root):
    """Return new bytes and full old/new SHA/diff evidence, with no writes."""
    root=Path(root); original={}
    for name,digest in ORIGINAL.items():
        path=root/name
        if path.is_symlink() or not path.is_file():
            raise ContractError('Ordinary pinned component source required')
        data=path.read_bytes()
        if hashlib.sha256(data).hexdigest()!=digest:
            raise ContractError('Unrecognized original component source: '+name)
        original[name]=data.decode()
    geometry=original['domains/construction_worker.py']
    geometry=_once(geometry,'def main():','def main(*, trusted_context=None):')
    geometry=_once(geometry,'    receipt,mapping=inspect_package(args.package,spec)',
        "    if trusted_context is None:\n"
        "        receipt,mapping=inspect_package(args.package,spec)\n"
        "    else:\n"
        "        from caesrbench.harbor.d3_component_capture_job import inspect_component_package\n"
        "        receipt,mapping=inspect_component_package(args.package,job,args.output,\n"
        "            stage_kind='geometry',trusted_context=trusted_context)")
    line="    (output/'capture.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\\n')"
    geometry=_once(geometry,line,line+"\n    if trusted_context is not None:\n"
        "        from caesrbench.harbor.d3_component_capture_job import write_raw_sidecar\n"
        "        write_raw_sidecar(args.package,job,str(output),receipt,\n"
        "            stage_kind='geometry',trusted_context=trusted_context)")
    appearance=original['domains/construction_reference_worker.py']
    appearance=_once(appearance,'def capture(package, job, output):',
        'def capture(package, job, output, *, trusted_context=None):')
    appearance=_once(appearance,
        "    verify_receipt(package, spec, job['accepted_receipt'])\n    receipt, mapping = inspect_package(package, spec)",
        "    if trusted_context is None:\n"
        "        verify_receipt(package, spec, job['accepted_receipt'])\n"
        "        receipt, mapping = inspect_package(package, spec)\n"
        "    else:\n"
        "        from caesrbench.harbor.d3_component_capture_job import inspect_component_package\n"
        "        first, _ = inspect_component_package(package,job,str(output),\n"
        "            stage_kind='appearance',trusted_context=trusted_context)\n"
        "        if first != job['accepted_receipt']:\n"
        "            raise ValueError('Native submission changed after acceptance')\n"
        "        receipt, mapping = inspect_component_package(package,job,str(output),\n"
        "            stage_kind='appearance',trusted_context=trusted_context)\n"
        "        if receipt != first:\n"
        "            raise ValueError('Native submission changed during repeated inspection')")
    appearance=_once(appearance,'    return manifest',
        "    if trusted_context is not None:\n"
        "        from caesrbench.harbor.d3_component_capture_job import write_raw_sidecar\n"
        "        write_raw_sidecar(package,job,str(output),receipt,\n"
        "            stage_kind='appearance',trusted_context=trusted_context)\n"
        "    return manifest")
    inspector=original['domains/construction_artifact.py']
    inspector=_once(inspector,'def inspect_package(root, contract):',
        "def inspect_package(root, contract):\n"
        "    if contract.get('task_id') != 'D3.2' or contract['limits']['package_bytes'] != 64*1024**2:\n"
        "        raise ValueError('Original D3.2 scientific contract required')")
    inspector=_once(inspector,"if total > contract['limits']['package_bytes']:",
        'if total > 512*1024**2:')
    changed={'domains/construction_worker.py':geometry,
             'domains/construction_reference_worker.py':appearance,
             'harbor/d32_component_inspector.py':inspector}
    files={}; evidence=[]
    for target,text in changed.items():
        source='domains/construction_artifact.py' if target.startswith('harbor/') else target
        compile(text,target,'exec')
        raw=text.encode();files[target]=raw
        evidence.append(dict(source=source,target=target,original_sha256=ORIGINAL[source],
            derived_sha256=hashlib.sha256(raw).hexdigest(),
            diff=''.join(difflib.unified_diff(original[source].splitlines(True),text.splitlines(True),
                fromfile='original/'+source,tofile='derived/'+target))))
    return files,evidence
