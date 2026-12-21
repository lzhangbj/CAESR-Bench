"""D5.5 transport retains one original C2 allocation across compile/execution."""
import json
from pathlib import Path
import time
from .artifact_backend import WORKSPACE_STAGE_MARKER
from .d52_native import D52NativeTransport,scoring_identity
from .d55_native_projection import PUBLIC
from .schema import ContractError


class D55NativeTransport(D52NativeTransport):
    """Same original allocation/runtime APIs, with D5.5-specific stage inputs."""
    async def helper(self,action,*args,seconds):
        from . import d55_native_guest
        s=self.sandbox
        if not s.clean or s._lock.locked():raise ContractError('D5.5 trusted transition requires stopped writers')
        raw=await s.trusted_exec(['/usr/bin/python3','-c',Path(d55_native_guest.__file__).read_text(),action,*args],timeout=seconds)
        return json.loads(raw)

    async def upload(self,projection,end):
        from .artifact_stream import transfer_tree
        s=self.sandbox;r=self.request;marker=dict(schema='harbor-workspace-stage-v1',state='ready',trees={});result={}
        for name in ('package','stage'):
            remaining=end-time.monotonic()
            if remaining<=0:raise TimeoutError('D5.5 input transfer exhausted original member/setup allowance')
            result[name]=await transfer_tree(s,projection/name,'/workspace/session/work/harbor-stage-inputs/'+name,
                upload=True,max_bytes=r.controls.transfer.max_bytes,protection=r.controls.transfer,seconds=remaining)
            marker['trees'][name]=result[name]['inventory_sha256']
        await s.trusted_exec(['/usr/bin/python3','-c',WORKSPACE_STAGE_MARKER,json.dumps(marker)],timeout=max(.001,end-time.monotonic()))
        return result

    async def setup(self,projection):
        s=self.sandbox;r=self.request
        report=await s.prepare_cluster(self.runtime.root,projection/'package'/PUBLIC,
            setup_seconds=r.controls.setup_seconds,training_pool=True)
        if scoring_identity(self.scoring_dependencies,required=True)!=self.scoring_identity:
            raise ContractError('D5.5 pinned scoring setup changed')
        end=min(s.setup_deadline,time.monotonic()+r.controls.transfer_seconds)
        await s.trusted_exec(['/usr/bin/python3','-c',WORKSPACE_STAGE_MARKER,
            json.dumps(dict(schema='harbor-workspace-stage-v1',state='pending',trees={}))],timeout=max(.001,end-time.monotonic()))
        report['d55_inputs']=await self.upload(projection,end)
        report['d55_aliases']=await self.helper('install',r.invocation.stage_id,seconds=max(.001,end-time.monotonic()))
        report['pinned_scoring_dependencies']=self.scoring_identity
        return report

    async def activate_execution(self,projection,plugin_sha,seconds):
        end=time.monotonic()+seconds
        await self.helper('pending',seconds=max(.001,end-time.monotonic()))
        transfers=await self.upload(projection,end)
        proof=await self.helper('activate',plugin_sha,seconds=max(.001,end-time.monotonic()))
        return dict(transfers=transfers,plugin=proof)

    async def check_plugin(self,sha,seconds):return await self.helper('plugin',sha,seconds=seconds)

    async def capture_member(self,invocation,status,destination,maximum):
        from .artifact_stream import transfer_tree,program
        s=self.sandbox;r=self.request
        if not s.clean or s._lock.locked():raise ContractError('D5.5 capture requires terminated writers')
        if invocation.stage_id=='compile':
            return await transfer_tree(s,'/workspace/session/work/output',destination,upload=False,
                max_bytes=maximum,protection=r.controls.transfer,seconds=r.controls.transfer_seconds)
        if status=='candidate_failed':
            Path(destination).mkdir(parents=True,exist_ok=False);return dict(candidate_failed=True)
        if invocation.stage_id=='execution':
            # The original SDK exclusively creates /output/run. Its declared
            # output is a directory; preserve the scorer's /upstream/states
            # namespace using the same bounded, link-rejecting tree stream.
            if tuple(invocation.expected_outputs)!=('states',):
                raise ContractError('D5.5 execution capture must contain the original states tree')
            destination=Path(destination);destination.mkdir(parents=True,exist_ok=False)
            return await transfer_tree(s,'/workspace/session/work/output/run/states',destination/'states',
                upload=False,max_bytes=maximum,protection=r.controls.transfer,seconds=r.controls.transfer_seconds)
        root='/workspace/session/work/harbor-d55-captures/'+invocation.stage_id
        end=time.monotonic()+r.controls.transfer_seconds
        report=json.loads(await s.trusted_exec(['/usr/bin/python3','-c',program(),'capture',
            '/workspace/session/work/output',root,json.dumps(list(invocation.expected_outputs)),str(maximum)],
            timeout=max(.001,end-time.monotonic())))
        if report.get('valid') is not True:raise ContractError('D5.5 operational capture/legality protection failed')
        await transfer_tree(s,root,destination,upload=False,max_bytes=maximum,protection=r.controls.transfer,
            seconds=max(.001,end-time.monotonic()))
        return report
