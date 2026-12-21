"""Static original source/asset/dependency projections for remaining C3 tasks.

This module never imports an interface or constructs a World. It reads the
selected frozen release, literal source allowlists and original asset manifests.
A projection is an installer input, not runtime or allocation authorization.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import PurePosixPath

from .c3_contract import check_profile,original_cases
from .c3_public import RELEASE_MANIFEST
from .c3_runtime import SIMULATOR_SUPPORT_FILES,_json,_root
from .registry import load_profiles
from .schema import ContractError,FileIdentity,digest,relative_path

TASKS=tuple(f'D{family}.{variant}' for family in (7,8,9) for variant in range(2,6))
D9_FOLDERS={'D9.2':'d9_2_load_passage','D9.3':'d9_3_docking',
            'D9.4':'d9_4_slung_load','D9.5':'d9_5_absolem'}


def task_descriptor(task_id):
    if task_id not in TASKS:raise ContractError('Explicit remaining C3 task required')
    profile=load_profiles(revision='round7')[task_id];check_profile(profile)
    if task_id.startswith('D7.'):
        from .tasks.d7 import TASKS as online
        row=online[task_id];folder=row.directory;interface=row.interface;count=0
    elif task_id.startswith('D8.'):
        from .tasks.d8 import TASKS as replay
        row=replay[task_id];folder=row.folder;interface='interface.py';count=row.replay_count
    else:folder=D9_FOLDERS[task_id];interface='interface.py';count=0
    return dict(task_id=task_id,profile=profile.data['profile'],profile_sha256=profile.sha256,
        mode=profile.data['execution_mode'],cases=list(original_cases(profile)),
        folder=folder,interface='src/caesrbench/tasks/'+folder+'/'+interface,replay_count=count,
        development_seconds=3600,final_seconds=None if task_id.startswith('D7.') else 1200)


def _source_allowlist(tree):
    selected=None
    for node in tree.body:
        if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='SIMULATOR_SOURCE_FILES' for t in node.targets):
            if selected is not None:raise ContractError('Repeated simulator source allowlist')
            selected=list(ast.literal_eval(node.value))
        elif isinstance(node,ast.AugAssign) and isinstance(node.target,ast.Name) and node.target.id=='SIMULATOR_SOURCE_FILES':
            if selected is None or not isinstance(node.op,ast.Add):raise ContractError('Unsupported simulator allowlist extension')
            selected.extend(ast.literal_eval(node.value))
    if not selected or len(set(selected))!=len(selected):raise ContractError('Complete unique original source allowlist required')
    for name in selected:relative_path(name)
    return selected


def _asset_expression(node,folder):
    if isinstance(node,ast.Name) and node.id in ('ROOT','HERE'):
        return '' if node.id=='ROOT' else folder.rstrip('/')
    if isinstance(node,ast.Constant) and isinstance(node.value,str):
        relative_path(node.value);return node.value
    if isinstance(node,ast.BinOp) and isinstance(node.op,ast.Div):
        return '/'.join(v for v in (_asset_expression(node.left,folder),_asset_expression(node.right,folder)) if v)
    raise ContractError('Unsupported original literal asset path')


@dataclass(frozen=True)
class TaskProjection:
    descriptor: dict
    sources: dict  # target relative to private src -> frozen release source
    dependencies: dict  # target relative to private site-packages -> release source
    dependency_manifests: dict
    authority_files: dict
    release_manifest_sha256: str

    @property
    def identity(self):
        return dict(schema='harbor-c3-task-projection-v1',descriptor=self.descriptor,sources=self.sources,
            dependencies=self.dependencies,dependency_manifests=self.dependency_manifests,
            authority_files=self.authority_files,release_manifest_sha256=self.release_manifest_sha256)

    @property
    def sha256(self):return digest(self.identity)


def project_task(release_root,task_id):
    """Resolve exact original selected bytes without evaluating task Python."""
    root=_root(release_root);RELEASE_MANIFEST.verify(root)
    release=_json(root/'RELEASE_MANIFEST.json')['files'];descriptor=task_descriptor(task_id);authorities={}
    folder='src/caesrbench/tasks/'+descriptor['folder']+'/'
    def read(name):
        if name not in release:raise ContractError('Missing original projection authority: '+name)
        FileIdentity(name,release[name]['sha256']).verify(root)
        authorities[name]=release[name]['sha256']
        return root/name
    tree=ast.parse(read(descriptor['interface']).read_text())
    sources={};dependencies={};manifests={}
    def add(source,target=None):
        relative_path(source);target=target or source.removeprefix('src/');relative_path(target)
        if source not in release:raise ContractError('Original source/asset missing: '+source)
        if target in sources and sources[target]!=source:raise ContractError('Conflicting original staged asset destination')
        sources[target]=source
    for name in release:
        if name.startswith('src/caesrbench/tasks/c3_common/') and name.endswith('.py'):add(name)
    for name in SIMULATOR_SUPPORT_FILES:add(name)
    for name in _source_allowlist(tree):add(folder+name)
    target_folder=folder.removeprefix('src/')
    def flat(prefix,names):
        if len({PurePosixPath(n).name for n in names})!=len(names):raise ContractError('Original flat assets have duplicate basenames')
        for name in names:add(prefix+name,target_folder+'assets/'+PurePosixPath(name).name)
    if task_id in ('D7.2','D7.5'):
        prefix='data/c3/assets/g1/'
        manifest=_json(read(prefix+'manifest.json'))
        if manifest.get('revision')!='f3b6013629c7b94f8ee93fd977b161fa8350f9bc':raise ContractError('Original G1 asset revision differs')
        for name,sha in manifest['files'].items():
            if release.get(prefix+name,{}).get('sha256')!=sha:raise ContractError('G1 asset manifest/release differs')
        flat(prefix,[*manifest['files'],'manifest.json'])
        if task_id=='D7.5':
            for name in ('compact_head.obj','visual_v10.blend','visual_v10.json'):
                add(folder+'derived/'+name,target_folder+'assets/'+name)
    elif task_id=='D7.3':flat('data/c3/assets/bdouble/',['industrial_sunset_02_2k.hdr','asset_receipt.json'])
    elif task_id=='D7.4':
        prefix='data/c3/assets/fetch/'
        manifest=_json(read(prefix+'manifest.json'))
        for item in manifest['files']:
            name=item['file'].removeprefix('source/')
            if release.get(prefix+name,{}).get('sha256')!=item['sha256']:raise ContractError('Fetch asset manifest/release differs')
        flat(prefix,[name.removeprefix(prefix) for name in release if name.startswith(prefix)])
        for name in release:
            if name.startswith(folder+'visual_assets/') and (name.endswith('.png') or name.endswith('/realism_irradiance.blend')):
                add(name,target_folder+'assets/'+PurePosixPath(name).name)
        if any(target_folder+'assets/'+name not in sources for name in ('DejaVuSans-Bold.ttf','DejaVu-COPYRIGHT')):
            raise ContractError('Original frozen Fetch font/license required; no ambient fallback')
    elif task_id.startswith('D8.'):
        asset_maps=[n.value for n in tree.body if isinstance(n,ast.Assign)
            and any(isinstance(t,ast.Name) and t.id=='SIMULATOR_ASSET_FILES' for t in n.targets)]
        if len(asset_maps)!=1 or not isinstance(asset_maps[0],ast.Dict):raise ContractError('Original D8 literal asset map required')
        for key,value in zip(asset_maps[0].keys,asset_maps[0].values):
            name=ast.literal_eval(key);relative_path(name)
            add(_asset_expression(value,folder),target_folder+'assets/'+name)
        # Original interfaces retain their canonical contract and explicitly add
        # its _contract.json staging alias after the initial literal asset map.
        add(folder+'contract.json')
        add(folder+'contract.json',target_folder+'assets/_contract.json')
    else:
        for name in release:
            if name.startswith(folder+'assets/'):add(name)
    dep=None
    if task_id=='D8.3':dep=('data/d8/runtime/jsbsim-1.2.3',{'jsbsim':['jsbsim','1.2.3']})
    elif task_id.startswith('D9.'):
        dep=('data/d9_shared/dependencies',{'shapely':['shapely','2.2.0'],'shapely.libs':['shapely','2.2.0']})
    if dep:
        prefix,pins=dep;name=prefix+'/manifest.json';value=_json(read(name))
        if value.get('schema')!='c3-simulator-runtime-v1' or value.get('python_abi')!='cp312' or value.get('packages')!=pins:
            raise ContractError('Exact original extra Python dependency ABI required')
        for target,sha in value['files'].items():
            relative_path(target);source=prefix+'/site-packages/'+target
            if release.get(source,{}).get('sha256')!=sha:raise ContractError('Original dependency manifest/release differs')
            dependencies[target]=source
        manifests[name]=release[name]['sha256']
    return TaskProjection(descriptor,dict(sorted(sources.items())),dict(sorted(dependencies.items())),manifests,dict(sorted(authorities.items())),RELEASE_MANIFEST.sha256)
