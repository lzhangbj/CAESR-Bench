"""Selected-component D3.2 public metadata and isolated checker generation."""
from dataclasses import asdict
import json
from pathlib import Path
import shutil
import subprocess
import sys

from .schema import ContractError, digest

VERSION='harbor-d32-separated-public-v1'
PREFIX='components/d31-d32/runtime/src/caesrbench/'


def verify(package,profile,receipt):
    from .d3_submission_policy import TrustedSource, prepare_policy_document, _exact
    from .c1_public import _sha
    trusted=TrustedSource(**receipt['trusted_source']);original=receipt['source_public_files']
    if (trusted.task_id!='D3.2' or profile.task_id!='D3.2'
        or trusted.source_release_sha256!=receipt['source_identity']['release.json']
        or trusted.source_public_inventory_sha256!=digest({'cases/D3.2/public/'+n:h for n,h in original.items()})):
        raise ContractError('D3.2 trusted original release/public identity differs')
    for name,pin in [('scene_contract.json',trusted.science_contract_file_sha256),
                     ('evaluation_schedule.json',trusted.evaluation_schedule_file_sha256),
                     ('task_policy.json',trusted.task_policy_file_sha256)]:
        if original[name]!=pin or _sha((package.public/name).read_bytes())!=pin:
            raise ContractError('D3.2 original scientific bytes differ')
    expected=prepare_policy_document(trusted=trusted,profile=profile,
        contract_bytes=(package.public/'scene_contract.json').read_bytes(),
        schedule_bytes=(package.public/'evaluation_schedule.json').read_bytes(),
        task_policy_bytes=(package.public/'task_policy.json').read_bytes())
    _exact(json.loads((package.public/'submission_policy.json').read_bytes()),expected)
    # Component science is never imported into the controller namespace.
    code="import runpy,sys;sys.path.insert(0,sys.argv[1]);runpy.run_path(sys.argv[2])['validate_metadata']()"
    proc=subprocess.run([sys.executable,'-I','-S','-B','-c',code,str(package.public/'interface'),
        str(package.public/'interface/blender_submission.py')],env={},capture_output=True,text=True,timeout=30)
    if proc.returncode:raise ContractError('Selected D3.2 checker semantics failed: '+proc.stderr[-2000:])
    return trusted


def prepare(release_root,destination,profile,*,source_identity):
    from .c1_public import (_source,_plain,_bytes,_budget,_inventory,_sha,PreparedC1Public,verify_public)
    from .d3_submission_policy import TrustedSource,prepare_policy_document
    from .d3_component_sources import derive_component_sources
    if profile.task_id!='D3.2':raise ContractError('Explicit D3.2 profile required')
    root,row,records=_source(release_root,profile,source_identity)
    source=root/row['public'];original=row['public_files']
    trusted=TrustedSource('D3.2',profile.sha256,source_identity.release_sha256,
        digest({row['public']+'/'+n:h for n,h in original.items()}),original['scene_contract.json'],
        original['evaluation_schedule.json'],original['task_policy.json'])
    policy=prepare_policy_document(trusted=trusted,profile=profile,
        contract_bytes=(source/'scene_contract.json').read_bytes(),schedule_bytes=(source/'evaluation_schedule.json').read_bytes(),
        task_policy_bytes=(source/'task_policy.json').read_bytes())
    from .tasks.d3 import _runtime_paths,VALIDATOR_FILES
    selected={n:records[n] for n in _runtime_paths(records,'components/d31-d32/runtime')}
    if not selected or sum(r['bytes'] for r in selected.values())>8*1024**2:
        raise ContractError('Bounded original component source inventory required')
    sources={}
    for name,record in selected.items():
        raw=(root/name).read_bytes()
        if len(raw)!=record['bytes'] or _sha(raw)!=record['sha256']:
            raise ContractError('Original component source differs: '+name)
        sources[name.removeprefix(PREFIX)]=raw
    derived,evidence=derive_component_sources(root/PREFIX)
    # Checker carries only the inspector overlay; no capture worker execution.
    checker_names=set(VALIDATOR_FILES)|{'tasks/d3_construction/workshop_interior.py'}
    sources={n:raw for n,raw in sources.items() if n in checker_names}
    if set(sources)!=checker_names:raise ContractError('Original component checker closure incomplete')
    sources['harbor/d32_component_inspector.py']=derived['harbor/d32_component_inspector.py']
    base=Path(__file__).parent
    for name in ('__init__.py','schema.py','d3_submission_policy.py'):
        sources['harbor/'+name]=(base/name).read_bytes()
    destination=_plain(destination)
    if destination.exists():raise ContractError('Absent D3.2 public destination required')
    destination.mkdir(parents=True)
    try:
        public=destination/'public';shutil.copytree(source,public)
        for name,raw in sources.items():
            target=public/'interface/caesrbench'/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
        (public/'budget.json').write_bytes(_bytes(_budget(profile,{})))
        (public/'submission_policy.json').write_bytes(_bytes(policy))
        checker=('import json\nfrom pathlib import Path\n'
            'from caesrbench.harbor.d3_submission_policy import TrustedSource,validate_submission_policy\n'
            'from caesrbench.harbor.schema import TaskProfile\n'
            'from caesrbench.harbor.d32_component_inspector import inspect_package as native_inspect\n'
            'PUBLIC=Path(__file__).resolve().parents[1]\n'
            'TRUSTED=TrustedSource(**'+repr(asdict(trusted))+')\n'
            'PROFILE=TaskProfile.from_dict('+repr(profile.data)+')\n'
            'def validate_metadata():\n'
            '    return validate_submission_policy((PUBLIC/"submission_policy.json").read_bytes(),trusted=TRUSTED,profile=PROFILE,\n'
            '        contract_bytes=(PUBLIC/"scene_contract.json").read_bytes(),schedule_bytes=(PUBLIC/"evaluation_schedule.json").read_bytes(),\n'
            '        task_policy_bytes=(PUBLIC/"task_policy.json").read_bytes())\n'
            'def inspect_package(root):\n'
            '    validate_metadata()\n'
            '    native,_=native_inspect(root,json.loads((PUBLIC/"scene_contract.json").read_bytes()))\n'
            '    return dict(files={n:r["sha256"] for n,r in native["files"].items()})\n')
        (public/'interface/blender_submission.py').write_text(checker)
        if (public/'TASK.md').exists():
            p=public/'TASK.md';p.write_text(p.read_text().replace('6000 active seconds','3600 active seconds')+
                '\nSubmission total512MiB; original64MiB scientific limits are unchanged. Active development3600 seconds; fixed deadline in budget.json.\n')
        if (public/'public_manifest.json').exists():
            files=_inventory(public);files.pop('public_manifest.json');(public/'public_manifest.json').write_bytes(_bytes(files))
        files=_inventory(public)
        reference={n:r['sha256'] for n,r in records.items() if n.startswith(row['private']+'/')}
        receipt=dict(schema_version=VERSION,task_id='D3.2',profile_sha256=profile.sha256,
            source_identity={f.path:f.sha256 for f in source_identity.files()},source_public_files=original,
            public_files=files,prepared_public_sha256=digest(files),trusted_source=asdict(trusted),
            component_source_files={n:r['sha256'] for n,r in selected.items()},
            component_reference_files=reference,component_grading_identity=row['grading_identity'],
            derived_sources=evidence,strategy='separate-submission-policy-v1',harbor_runtime_qualified=False,official_run=False)
        raw=_bytes(receipt);(destination/'public_binding.json').write_bytes(raw)
        package=PreparedC1Public(destination,_sha(raw));verify_public(package,profile);return package
    except BaseException:
        shutil.rmtree(destination);raise
