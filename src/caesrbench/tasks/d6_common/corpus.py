"""D6 native corpus selection, identity binding and versioned report metadata."""
import json
import hashlib
from pathlib import Path
from caesrbench.tasks.c2_common.corpus import validate_candidate_manifest, report_metadata


def validate_native_corpus(base, *, cases, public=None, require_references=False):
    base=Path(base).resolve();path=base/'corpus.json'
    if not path.is_file():return None  # Immutable historical packages retain their own gates.
    manifest=json.loads(path.read_text());relative=Path(manifest['design']['path'])
    if relative.is_absolute() or '..' in relative.parts:raise ValueError('Invalid corpus design binding')
    from caesrbench.tasks.c2_common.release import corpus_root
    root=corpus_root(base,relative)
    if len(cases)!=len(set(cases)) or set(cases)!=set(manifest['cases']):raise ValueError('Native inventory differs from corpus core inventory')
    if public is None:public=base/({'D6.1':'package/public','D6.5':'release-r2/public'}.get(manifest['task_id'],'public'))
    exposed=json.loads((Path(public)/'corpus.json').read_text())
    validate_candidate_manifest(manifest,root=root,config=manifest,public_manifest=exposed,require_references=require_references)
    coverage=json.loads((root/relative).read_text())
    for sample in coverage['samples']:
        if sample['role']!='core_test':continue
        n=sample['native_case_id'];task=manifest['task_id']
        control,reference={
            'D6.1':(base/'package/private/cases'/n/'controls.json',base/'package/private/cases'/n/'truth.npz'),
            'D6.2':(base/'private'/(n+'_controls.json'),base/'private'/(n+'_reference.npz')),
            'D6.3':(base/'private_final'/(n+'.json'),base/'private_results'/n/'reference.json'),
            'D6.4':(base/'private/controls'/(n+'.json'),base/'private/results'/(n+'.npz')),
            'D6.5':(base/'release-r2/public/cases'/n/'inputs.json',base/'release-r2/private'/(n+'.npz'))}[task]
        if hashlib.sha256(control.read_bytes()).hexdigest()!=sample['control_identity']['sha256']:
            raise ValueError('Native control differs from design: '+n)
        bound=sample.get('reference_identity')
        if bound and hashlib.sha256(reference.read_bytes()).hexdigest()!=bound['sha256']:
            raise ValueError('Native reference differs from design: '+n)
    return manifest


def native_metadata(base, cases):
    manifest=validate_native_corpus(base,cases=list(cases))
    return report_metadata(manifest) if manifest else {}
