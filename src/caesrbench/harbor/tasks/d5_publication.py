"""Static declarations for prepared D5 development inputs (no execution grant).

D51/53 accept the expanded shared provider configuration. D52/55 accept the
inline-binding build configuration. D54 keeps its existing publisher/provider;
its declaration here is useful for static inspection, not a replacement route.
"""
from copy import deepcopy
import json
from pathlib import Path
import shutil

from ..publication_contract import PublicationRecipe, StaticSource
from ..schema import ContractError, FileIdentity, TaskBinding, TaskProfile, canonical_bytes


def _json(descriptor):
    path = Path(descriptor['path'])
    FileIdentity(path.name, descriptor['sha256']).verify(path.parent)
    return json.loads(path.read_bytes())


def _binding(config):
    value = config['binding']
    return TaskBinding.from_dict(_json(value) if set(value) == {'path', 'sha256'} else value)


def _runtime(value):
    root = Path(value['root'])
    FileIdentity(**value['manifest']).verify(root)
    return json.loads((root/value['manifest']['path']).read_bytes())


def _public_source(value):
    from ..c2_public import PreparedC2Public
    receipt = PreparedC2Public(Path(value['path']), value['sha256']).receipt()
    return StaticSource('public', value['path'],
                        ('public_binding.json', *('public/'+n for n in receipt['public_files'])))


def _metadata(name, value):
    _json(value)
    path = Path(value['path'])
    return StaticSource(name, str(path.parent), (path.name,))


def describe(config: dict) -> PublicationRecipe:
    binding = _binding(config); task = binding.task_id
    if task not in ('D5.1', 'D5.2', 'D5.3', 'D5.4', 'D5.5'):
        raise ContractError('Exact D5 publication task required')
    profile = TaskProfile.from_dict(config['profile']); binding.validate_identity(profile)
    keys = ['package_root', 'binding', 'profile', 'runtime']
    sources = []
    if task in ('D5.1', 'D5.3'):
        keys += ['post_runtime', 'case_ids', 'public_prefix']
        runtime = _runtime(config['runtime'])
        context = runtime['d5_context']
        manifest_descriptor, public = context['manifest'], context['public']
        sources += [StaticSource(name, config[name]['root'], None) for name in ('runtime', 'post_runtime')]
        if runtime['base_runtime'] != config['post_runtime'] or context['task_id'] != task:
            raise ContractError('D5 development runtime/context differs from post runtime/task')
    else:
        keys += ['manifest', 'public']
        manifest_descriptor, public = config['manifest'], config['public']
        if task == 'D5.4':
            keys += ['context', 'inputs']
            sources += [StaticSource(n, config[n]['directory'], None) for n in ('runtime', 'inputs')]
            sources += [_metadata(n, config[n]) for n in ('binding', 'context')]
        else:
            keys += ['development_dependencies', 'scoring_dependencies']
            if task == 'D5.5': keys += ['report_bytes']
            # The original verifier requires runtime == package/RUNTIME.
            root = Path(config['package_root'])
            if not Path(config['runtime']['root']).is_relative_to(root):
                raise ContractError('D52/D55 runtime must remain inside its bound package')
            _runtime(config['runtime'])
            if set(config['binding']) == {'path', 'sha256'}:
                raise ContractError('Publish D52/D55 inline build binding before creating a new sidecar')
            for name, receipt in (('development_dependencies', 'dependencies.json'),
                                  ('scoring_dependencies', 'scoring-dependencies.json')):
                value = config[name]; directory = Path(value['directory'])
                FileIdentity(receipt, value['receipt_sha256']).verify(directory)
                data = json.loads((directory/receipt).read_bytes())
                files = (tuple(data['files']) if name == 'development_dependencies' else
                         tuple(module+'/'+n for module, rows in data['files'].items() for n in rows))
                sources.append(StaticSource(name.replace('_', '-'), str(directory), (receipt, *files)))
    manifest = _json(manifest_descriptor)
    # Original constructors use all five tasks' small bootstrap metadata.
    from ..d55_native_binding import bootstrap_files
    files = set(bootstrap_files(manifest))
    files.update(f.path for f in (binding.selector, binding.release_manifest,
                 *binding.public_files, *binding.private_files, *(binding.runtime_files or ())))
    sources += [StaticSource('package', config['package_root'], tuple(sorted(files))),
                _metadata('manifest', manifest_descriptor), _public_source(public)]
    caches = ('d54-controller', 'd5.bound-runtime-v1', 'd5.installed-adapter-v1')
    if task == 'D5.4': caches += ('d54-context', 'd54-runtime', 'd54-facade', 'd54-public')
    return PublicationRecipe(task, tuple(sources), tuple(keys), caches)


def relocate(static_config: dict, roots: dict[str, str]) -> dict:
    result = deepcopy(static_config); task = TaskProfile.from_dict(result['profile']).task_id
    old_package = Path(result['package_root']); result['package_root'] = roots['package']
    def metadata(name, value):
        return dict(value, path=str(Path(roots[name])/Path(value['path']).name))
    if task in ('D5.1', 'D5.3'):
        result['post_runtime']['root'] = roots['post_runtime']
        # The original D51/53 verifier binds permission bits as well as bytes.
        # The public copier strips write bits; restore the declared bits only
        # in this independent copy. launch() supplies readonly mount sealing.
        post = _runtime(result['post_runtime'])
        for name, row in post['files'].items():
            FileIdentity(name, row['sha256']).verify(Path(roots['post_runtime']))
            if type(row['mode']) is not int or not 0 <= row['mode'] <= 0o777:
                raise ContractError('Invalid original D5 runtime member mode')
            (Path(roots['post_runtime'])/name).chmod(row['mode'])
        result['runtime']['root'] = roots['runtime']
        value = _runtime(result['runtime'])
        value['base_runtime'] = deepcopy(result['post_runtime'])
        value['d5_context']['manifest'] = metadata('manifest', value['d5_context']['manifest'])
        value['d5_context']['public']['path'] = roots['public']
        result['runtime']['root'] = roots['runtime']
        path = Path(roots['runtime'])/result['runtime']['manifest']['path']
        raw = canonical_bytes(value)
        path.chmod(0o644); path.write_bytes(raw); path.chmod(0o444)
        import hashlib
        result['runtime']['manifest']['sha256'] = hashlib.sha256(raw).hexdigest()
    else:
        result['manifest'] = metadata('manifest', result['manifest'])
        result['public']['path'] = roots['public']
        if task == 'D5.4':
            for name in ('binding', 'context'): result[name] = metadata(name, result[name])
            for name in ('runtime', 'inputs'): result[name]['directory'] = roots[name]
        else:
            relative = Path(result['runtime']['root']).relative_to(old_package)
            result['runtime']['root'] = str(Path(roots['package'])/relative)
            for name in ('development_dependencies', 'scoring_dependencies'):
                result[name]['directory'] = roots[name.replace('_', '-')]
            # These are already declared runtime bytes, copied only from the
            # publication copy to the original adjacent-controller ABI location.
            from ..d52_native_metric import SITE_PREFIX, DEPENDENCIES
            files = _runtime(result['runtime'])['files']
            site = Path(roots['controller']).parent
            for name in files:
                if name.startswith(tuple(SITE_PREFIX+n+'/' for n in DEPENDENCIES)):
                    FileIdentity(name, files[name]).verify(Path(result['runtime']['root']))
                    source = Path(result['runtime']['root'])/name
                    target = site/name.removeprefix(SITE_PREFIX)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target); target.chmod(0o444 | (source.stat().st_mode & 0o111))
    return result


def validate_static(static_config: dict) -> None:
    from ..artifact_backend import RuntimeBundle, controller_code_identity
    from ..c2_public import PreparedC2Public, verify_public
    binding = _binding(static_config); task = binding.task_id
    root = Path(static_config['package_root']); profile = TaskProfile.from_dict(static_config['profile'])
    binding.verify(root, profile)
    if task in ('D5.1', 'D5.3'):
        from ..artifact_development_runtime import ArtifactDevelopmentRuntime
        from ..d5_native_runtime import D5Runtime, verify_binding_runtime
        from ..d5_development import context_for
        r = static_config['runtime']; p = static_config['post_runtime']
        runtime = ArtifactDevelopmentRuntime(Path(r['root']), FileIdentity(**r['manifest']), r['kind'])
        post = D5Runtime(Path(p['root']), FileIdentity(**p['manifest']), p['kind'])
        runtime.verify(); post.verify(); verify_binding_runtime(binding, post)
        context = context_for(runtime, task); context.adapter(binding, profile, root)
        _, public = context.verify(); verify_public(public, profile)
        if runtime.base.identity != post.identity:
            raise ContractError('Published development/post runtimes differ')
    elif task == 'D5.4':
        from ..d54_development_binding import installed_adapter
        from ..d54_development_context import D54DevelopmentContext
        from ..d54_native_runtime import D54RoleRuntime
        from ..d54_development_remote_inputs import D54FacadeStaticInputs
        public = PreparedC2Public(Path(static_config['public']['path']), static_config['public']['sha256'])
        installed_adapter(root, binding, profile, _json(static_config['manifest']), public)
        D54DevelopmentContext(canonical_bytes(_json(static_config['context'])).decode()).verify(binding, root)
        for name, cls in (('runtime', D54RoleRuntime), ('inputs', D54FacadeStaticInputs)):
            value = static_config[name]; cls(Path(value['directory']), value['receipt_sha256']).verify()
        verify_public(public, profile)
    elif task in ('D5.2', 'D5.5'):
        from ..d52_native import verify_bound_runtime, MANIFEST
        from ..d52_native_metric import verify_controller_numerics
        from ..c2_development_dependencies import PinnedDevelopmentDependencies
        from ..scoring_dependencies import PinnedScoringDependencies
        r = static_config['runtime']; runtime = RuntimeBundle(Path(r['root']), FileIdentity(**r['manifest']), r['kind'])
        if runtime.manifest.sha256 != MANIFEST:
            raise ContractError('Original D52/D55 runtime identity required')
        runtime.verify(); verify_bound_runtime(binding, root, runtime); verify_controller_numerics(runtime)
        for name, cls in (('development_dependencies', PinnedDevelopmentDependencies), ('scoring_dependencies', PinnedScoringDependencies)):
            value = static_config[name]; cls(Path(value['directory']), value['receipt_sha256']).verify()
        if task == 'D5.2':
            from ..d52_development import installed_adapter
            installed_adapter(root, static_config['manifest'], static_config['public'], binding)
        else:
            from ..d55_development import installed_adapter
            installed_adapter(root, static_config['manifest'], static_config['public'], binding, profile)
        verify_public(PreparedC2Public(Path(static_config['public']['path']), static_config['public']['sha256']), profile)
    else:
        raise ContractError('Exact D5 publication task required')
    controller_code_identity()
