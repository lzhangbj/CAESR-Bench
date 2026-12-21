"""D54 task-owned shell calls on an already owned original support lease."""
import asyncio
import hashlib
import json
import time
import uuid
from .schema import ContractError,canonical_bytes,digest
from .tool_errors import RecoverableToolError
from .tool_feedback import command_feedback
from . import d54_shell_guest as guest

LOADER="import json,sys;v=json.loads(sys.stdin.buffer.read(131073));s=v['source'];exec(compile(s,'<bound-d54-public-shell>','exec'),n:={'__name__':'d54_bound_shell'});print(json.dumps(n['execute'](v['request']),allow_nan=False))"


class D54ShellTransport:
    def __init__(self,backend):
        from .d54_development_backend import D54DevelopmentBackend
        from .d54_shell_controller import CONTRACT
        if type(backend) is not D54DevelopmentBackend or backend.factory.interface!=CONTRACT:
            raise ContractError('Exact owned D54 public shell backend required')
        self.backend=backend;self.running=False;self.failed=False;self.sequence=0;self.last_result=None
    async def execute(self,argv,seconds,*,_image_capture=False):
        if self.running or self.failed:raise ContractError('D54 shell is active or cleanup unconfirmed')
        b=self.backend;seconds=min(seconds,b._active());self.sequence+=1
        # Match the existing guest.spec boundary before dispatching the trusted
        # child. User argument overflow is not a broken remote transport.
        if (type(argv) not in (tuple,list) or not argv or len(argv)>256
                or any(type(x) is not str or '\0' in x for x in argv)):
            raise RecoverableToolError('d54_invalid_command')
        try:argv_bytes=sum(len(x.encode('utf-8')) for x in argv)
        except UnicodeEncodeError as exc:raise RecoverableToolError('d54_invalid_command') from exc
        if argv_bytes>32768:raise RecoverableToolError('d54_invalid_command')
        from .d54_native_control import command
        base,env=command('support');argv_prefix=base[:base.index('-m')]
        request=dict(schema=guest.SCHEMA,nonce=uuid.uuid4().hex,lease_id=b.pod_uid,argv=list(argv),seconds=seconds,
            expires_at_unix=time.time()+seconds,support_capacity_bytes=b.factory.partition.support_work_mib*1024**2)
        message=dict(source=guest.program(),request=request);raw=canonical_bytes(message)
        if len(raw)>131072:raise RecoverableToolError('invalid_command')
        self.running=True
        cleanup_end=time.monotonic()+seconds+guest.CLEANUP_SECONDS
        try:
            # Candidate argv exists only in stdin data consumed by the fixed
            # guest launcher. It never enters trusted argv, env or Python code.
            call=['/usr/bin/env','-i',*[k+'='+v for k,v in sorted(env.items())],*argv_prefix,'-c',LOADER]
            result=json.loads(await b.sandbox.role('support')._exec(call,data=raw,timeout=seconds+guest.CLEANUP_SECONDS,
                output_limit=3*1024**2))
            if time.monotonic()>=cleanup_end:raise TimeoutError('D54 shell response exceeded original cleanup envelope')
            expected=hashlib.sha256(json.dumps(request,sort_keys=True,separators=(',',':')).encode()).hexdigest()
            if (result.get('schema')!=guest.SCHEMA or result.get('request_sha256')!=expected
                    or result.get('cleanup_confirmed') is not True or result.get('surviving_host_processes')
                    or result.get('guest_gpu_devices')!=[] or result.get('host_uds')!='none'):
                raise ContractError('D54 shell return lacks exact stopped guest proof')
            self.last_result=canonical_bytes(result)
            if result.get('status')=='output_limit':
                raise RecoverableToolError('command_output_limit')
            if result.get('status') in ('infrastructure_error','cancelled'):
                raise ContractError('D54 shell transport failed or exceeded explicit output protection')
            if not _image_capture:
                # Bound only logged streams; retain complete status/cleanup and
                # metadata. The separate d54-public facade route never enters.
                result=command_feedback(result)
            return result
        except RecoverableToolError:
            raise
        except BaseException:
            self.failed=True;b.state='failed';raise
        finally:self.running=False
    def stopped(self):
        if self.running or self.failed:raise ContractError('D54 public shell writer stop unconfirmed; Pod cleanup required')
        return True
    async def read_image(self,path,max_bytes,seconds):
        from .image_preview import IMAGE_READER,parse_image_result
        result=await self.execute(('python3','-c',IMAGE_READER,path,str(max_bytes)),seconds,_image_capture=True)
        return parse_image_result(result)
