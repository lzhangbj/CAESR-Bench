"""Single-use D2.1 native development lease, with public-only task inputs.

Commands use the existing isolated command supervisor. Every command must
confirm descendant cleanup; submission pauses admission while an immutable
snapshot is copied. A rejected snapshot can resume the same lease and clock.
"""
from __future__ import annotations
import asyncio
import base64
import inspect
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

from .artifact_backend import (RuntimeBundle, C1_KIND, NativeTransport, execution_profile,
                               controller_code_identity, _plain, _sha)
from .schema import ContractError, digest, canonical_bytes


from .image_preview import IMAGE_READER, parse_image_result


class D21DevelopmentFactory:
    def __init__(self, *, binding, profile, package_root, controls, runtime,
                 directory, launch_check, transport_factory=None):
        if (binding.task_id!='D2.1' or not isinstance(runtime,RuntimeBundle) or runtime.kind!=C1_KIND
                or not callable(launch_check)):
            raise ContractError('Exact D2.1 runtime and independent launch gate required')
        binding.verify(package_root,profile)
        stage=next(s for s in profile.stages if s.stage_id=='development')
        public=binding.stage_files('development')
        if (stage.data['kind']!='development' or stage.data['active_seconds']!=3600
                or public['private'] or public['runtime'] or public['metadata'] or set(public['public'])!=set(binding.public_files)):
            raise ContractError('Development must select only the complete public case')
        if runtime.verify(full=False).get('profile_sha256')!=profile.sha256:
            raise ContractError('Development provisioning profile differs')
        self.binding,self.profile,self.package_root=binding,profile,_plain(package_root)
        self.controls,self.runtime,self.directory=controls,runtime,_plain(directory)
        self.launch_check,self.transport_factory=launch_check,transport_factory
        self.stage=stage;self.execution_profile=execution_profile(stage.data,c1=True)
        self.code_sha=digest(controller_code_identity()) if transport_factory is None else None
        self.created=False
        self.backend_id='native-development-v1:'+digest(self.identity())

    def identity(self):
        return dict(task_id='D2.1',binding_sha256=self.binding.sha256,profile_sha256=self.profile.sha256,
            runtime=self.runtime.identity,directory=str(self.directory),controller_code_sha256=self.code_sha,
            recording_transport=self.transport_factory is not None,development_seconds=3600)

    def verify(self):
        self.binding.verify(self.package_root,self.profile)
        self.runtime.verify(full=False)
        if self.code_sha is not None and digest(controller_code_identity())!=self.code_sha:
            raise ContractError('Installed development controller changed')

    def __call__(self):
        if self.created:raise ContractError('Development lease cannot retry or restart')
        self.verify();self.created=True
        return D21DevelopmentBackend(self)


class D21DevelopmentBackend:
    def __init__(self,factory):
        self.factory=factory;self.transport=None;self.state='new';self.guard=None
        self.lock=asyncio.Lock();self.last_snapshot=None

    def set_allocation_check(self,check):
        if self.guard is not None or self.state!='new' or not callable(check):
            raise ContractError('Development allocation guard must be bound once')
        self.guard=check

    async def authorize(self):
        for check in (self.factory.launch_check,self.guard):
            if check is None:raise ContractError('Development requires the executing supervisor guard')
            result=check()
            if inspect.isawaitable(result):result=await result
            if result is False:raise ContractError('Development allocation denied')

    @property
    def setup_deadline(self):return getattr(self.transport,'setup_deadline',None)

    async def allocate(self):
        if self.state!='new':raise ContractError('Development allocation is single-use')
        self.state='allocating';f=self.factory;f.verify()
        await asyncio.to_thread(f.runtime.verify)
        await self.authorize()
        f.directory.mkdir(parents=True,exist_ok=False)
        request=SimpleNamespace(binding=f.binding,profile=f.profile,controls=f.controls,directory=f.directory,
                                invocation=SimpleNamespace(stage_id='development'))
        self.transport=(f.transport_factory or NativeTransport)(request,f.runtime,f.execution_profile)
        self.transport.set_allocation_check(self.authorize)
        return await self.transport.allocate()

    async def setup(self):
        if self.state!='allocating' or self.transport is None:raise ContractError('Missing development allocation')
        f=self.factory;f.verify();root=f.directory/'projection';public=root/'public';public.mkdir(parents=True)
        prefix='cases/D2.1/public/'
        files={}
        for item in f.binding.stage_files('development')['public']:
            if not item.path.startswith(prefix):raise ContractError('Unknown D2.1 public namespace')
            item.verify(f.package_root);target=public/item.path[len(prefix):]
            target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(f.package_root/item.path,target)
            target.chmod(0o444|((f.package_root/item.path).stat().st_mode&0o111))
            if _sha(target)!=item.sha256:raise ContractError('Public projection changed')
            files[item.path]=item.sha256
        (f.directory/'public-projection.json').write_bytes(canonical_bytes(dict(files=files,private_files=[]))+b'\n')
        result=await self.transport.setup(root);f.verify();self.state='active';return result

    def _ready(self,state):
        if self.state!=state or self.transport is None:raise ContractError('Development lease state mismatch')
        sandbox=self.transport.sandbox
        if sandbox.closed or not sandbox.clean or sandbox._lock.locked():
            raise ContractError('Native command writers or cleanup are unconfirmed')

    async def execute(self,argv,seconds):
        async with self.lock:
            self._ready('active')
            try:
                result=await self.transport.execute(list(argv),seconds)
                from .tool_errors import check_command_result
                check_command_result(result)
                self._ready('active');return result
            except BaseException:
                self.state='failed';raise

    async def read_image(self,path,max_bytes,seconds):
        result=await self.execute(('python3','-c',IMAGE_READER,path,str(max_bytes)),seconds)
        return parse_image_result(result)

    async def stop_writers(self,seconds):
        async with self.lock:
            self._ready('active');self.state='paused';return True

    async def collect_submission(self,destination,protection,seconds):
        from .lifecycle import CandidateSubmissionError
        from caesrbench.runtime.kubernetes_backend import InvalidArtifact
        async with self.lock:
            self._ready('paused')
            try:
                # No commands can enter while paused; the trusted snapshot is
                # immutable, but the same sandbox remains repairable on rejection.
                async with asyncio.timeout(seconds):
                    result=await self.transport.sandbox.collect_directory(destination,source='submission',freeze=False,compressed=True)
                self._ready('paused')
                self.last_snapshot=result
            except InvalidArtifact as exc:
                # This legacy native exception also wraps inventory drift and
                # transport limits. Only exact known structural rejections are
                # repairable; unknown reasons retain the infrastructure route.
                structural={'artifact links and special files forbidden',
                            'artifact must contain single-link regular files',
                            'artifact requires a nonempty inventory'}
                if str(exc) in structural:
                    try:self._ready('paused')
                    except BaseException:
                        self.state='failed';raise
                    raise CandidateSubmissionError('Native stopped snapshot has invalid candidate structure') from exc
                self.state='failed';raise
            except BaseException:
                self.state='failed';raise

    async def resume_writers(self,seconds):
        async with self.lock:
            self._ready('paused');self.state='active';return True

    async def close(self):
        self.state='closing'
        clean=True if self.transport is None else await self.transport.close()
        self.state='closed' if clean is True else 'unknown'
        return dict(cleanup_confirmed=clean is True,backend='native-development-v1',task_id='D2.1')
