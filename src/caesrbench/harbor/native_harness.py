"""Native Claude Code loop with only trusted remote task tools over local MCP.

The CLI owns reasoning, tool selection and compaction. No one-action JSON model
adapter is used. Local task shell/file tools are disabled; submitted programs
are executed only by DevelopmentController's explicit remote backend.
"""
from __future__ import annotations
import asyncio
import hashlib
import hmac
import json
import math
import os
import re
from pathlib import Path
import signal
import sys
import time
import uuid

from .tool_errors import call_tool, record_failure, failure_event, mcp_failure_context
from .development_run import TOOLS
from .native_usage import NativeUsage
from .schema import ContractError,canonical_bytes

MAX_MESSAGE=2*1024**2
MAX_OUTPUT=16*1024**2
# Generic CLI transcript throughput, independent of MCP/stderr/line limits.
CLI_STDOUT_BYTES=256*1024**2
ALLOWED_TOOLS=tuple('mcp__caesrbench__'+t['name'] for t in TOOLS)


class DevelopmentMCP:
    """Finite local HTTP MCP endpoint; auth and request IDs never enter guests."""
    def __init__(self,controller,*,tool_contract=None):
        from .d54_harness import verify_controller_contract,MESSAGE_BYTES
        self.tool_contract=verify_controller_contract(controller,tool_contract)
        self.max_message=MESSAGE_BYTES if self.tool_contract is not None else MAX_MESSAGE
        self.max_output=MESSAGE_BYTES if self.tool_contract is not None else MAX_OUTPUT
        self.controller=controller;self.secret=uuid.uuid4().hex;self.session=uuid.uuid4().hex
        self.enabled=False;self.server=None;self.tasks=set();self.calls=set()
        self.request_sequence=0
        if self.tool_contract is not None:
            from .d54_native_tools import native_tools
            self.diagnostic_tools={row['name'] for row in native_tools()}
        else:self.diagnostic_tools={row['name'] for row in TOOLS}

    async def start(self):
        self.server=await asyncio.start_server(self._connection,'127.0.0.1',0,limit=self.max_message+8192)
        self.port=self.server.sockets[0].getsockname()[1]
        # Claude's HTTP transport otherwise aborts long tool calls after 60s.
        # This client allowance does not alter the controller's fixed deadline.
        timeout_ms=min(2147483647,max(60000,math.ceil(self.controller.remaining()*1000)+60000))
        return dict(type='http',url=f'http://127.0.0.1:{self.port}/mcp',
                    headers={'Authorization':'Bearer '+self.secret},timeout=timeout_ms)

    async def close(self):
        self.enabled=False
        if self.server:self.server.close();await self.server.wait_closed()
        tasks=list(self.tasks)
        for task in tasks:task.cancel()
        if tasks:
            done,pending=await asyncio.wait(tasks,timeout=self.controller.job.controls.cleanup_seconds)
            for task in done:
                if not task.cancelled():task.exception()
            if pending:raise ContractError('MCP task cancellation did not drain; no release authorized')

    async def _connection(self,reader,writer):
        task=asyncio.current_task();self.tasks.add(task)
        # A server ordinal correlates failures without retaining caller-controlled IDs.
        self.request_sequence=min(self.request_sequence+1,1000001)
        diagnostic=dict(request_sequence=self.request_sequence,operation='request',
                        tool='unknown',result_ready=False,response_bytes=None)
        token=mcp_failure_context.set(diagnostic)
        try:
            async with asyncio.timeout(min(30,max(.01,self.controller.remaining()))):
                head=await reader.readuntil(b'\r\n\r\n')
                if len(head)>8192:raise ContractError('HTTP header protection')
                lines=head.decode('ascii').split('\r\n');method,path,version=lines[0].split(' ')
                headers={}
                for line in lines[1:]:
                    if not line:continue
                    k,sep,v=line.partition(':');k=k.lower()
                    if not sep or k in headers:raise ContractError('HTTP duplicate/malformed header')
                    headers[k]=v.strip()
                if (method!='POST' or path!='/mcp' or version not in ('HTTP/1.0','HTTP/1.1')
                        or headers.get('host')!=f'127.0.0.1:{self.port}' or 'origin' in headers
                        or 'transfer-encoding' in headers or not hmac.compare_digest(headers.get('authorization',''),'Bearer '+self.secret)):
                    await self._respond(writer,403,dict(error='Local MCP request denied'));return
                size=int(headers.get('content-length','-1'))
                if not 0<=size<=self.max_message:raise ContractError('HTTP body protection')
                raw=await reader.readexactly(size)
                def pairs(rows):
                    result={}
                    for k,v in rows:
                        if k in result:raise ContractError('Duplicate RPC key')
                        result[k]=v
                    return result
                value=json.loads(raw,object_pairs_hook=pairs);canonical_bytes(value)
            if not isinstance(value,dict) or value.get('jsonrpc')!='2.0':raise ContractError('JSON RPC object required')
            name=value.get('method');params=value.get('params',{})
            if name=='notifications/initialized':await self._respond(writer,202,None);return
            request_id=value.get('id')
            if type(request_id) not in (str,int):raise ContractError('Explicit RPC request ID required')
            if name!='initialize' and headers.get('mcp-session-id')!=self.session:raise ContractError('MCP session differs')
            if name=='initialize':
                version=params.get('protocolVersion')
                if version not in ('2024-11-05','2025-03-26','2025-06-18'):version='2025-03-26'
                result=dict(protocolVersion=version,capabilities={'tools':{}},serverInfo={'name':'caesrbench-development','version':'1'})
            elif name=='tools/list':
                if self.tool_contract is not None:
                    from .d54_native_tools import native_tools
                    result={'tools':native_tools()}
                else:
                    from .c3_agent_tools import native_tools
                    result={'tools':native_tools(self.controller)}
            elif name=='ping':result={}
            elif name=='tools/call':
                tool=params.get('name') if isinstance(params,dict) else None
                diagnostic['tool']=tool if type(tool) is str and tool in self.diagnostic_tools else 'unknown'
                diagnostic['operation']='dispatch'
                if not self.enabled:raise ContractError('Native tool initialization is not verified')
                key=(type(request_id).__name__,request_id)
                if key in self.calls:raise ContractError('Duplicate action ID; no ambiguous action retry')
                if len(self.calls)>=100000:raise ContractError('MCP control metadata protection exhausted')
                self.calls.add(key)
                content,is_error=await call_tool(self.controller,params.get('name'),params.get('arguments',{}))
                result=dict(content=content,isError=is_error)
                diagnostic.update(operation='result-ready',result_ready=True)
            else:raise ContractError('Unsupported MCP method')
            await self._respond(writer,200,dict(jsonrpc='2.0',id=request_id,result=result),diagnostic=diagnostic)
        except asyncio.CancelledError:raise
        except Exception as exc:
            if 'name' in locals() and name=='tools/call':record_failure(self.controller,exc,phase='mcp')
            try:await self._respond(writer,400,dict(error=type(exc).__name__))
            except (OSError,RuntimeError):pass
        finally:
            writer.close()
            try:await writer.wait_closed()
            except (OSError,asyncio.CancelledError):pass
            self.tasks.discard(task)
            mcp_failure_context.reset(token)

    async def _respond(self,writer,status,value,*,diagnostic=None):
        if diagnostic is not None:diagnostic['operation']='serialize'
        body=b'' if value is None else canonical_bytes(value)
        if diagnostic is not None:diagnostic['response_bytes']=len(body)
        if len(body)>self.max_output:
            if self.tool_contract is not None:
                from .d54_harness import D54TransportLimit
                raise D54TransportLimit('D54 MCP output exceeds explicit 64 MiB protection')
            raise ContractError('MCP output protection exhausted')
        if diagnostic is not None:diagnostic['operation']='write'
        writer.write(f'HTTP/1.1 {status} Response\r\nContent-Type: application/json\r\nMcp-Session-Id: {self.session}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n'.encode()+body)
        if diagnostic is not None:diagnostic['operation']='drain'
        await writer.drain()


class _StdoutStatistics:
    """Fixed-cardinality scalar observations; never retain event content or labels."""
    TYPES = ('system', 'assistant', 'user', 'result', 'stream_event', 'other', 'unparsed')

    def __init__(self):
        self.rows = {name: dict(count=0, bytes=0, max_line_bytes=0) for name in self.TYPES}

    def observe(self, size, event=None):
        kind = event.get('type') if type(event) is dict else None
        bucket = kind if type(kind) is str and kind in self.TYPES[:-2] else 'other'
        if event is None: bucket = 'unparsed'
        row = self.rows[bucket]
        row['count'] += 1
        row['bytes'] += size
        row['max_line_bytes'] = max(row['max_line_bytes'], size)

    def receipt(self):
        return {name: dict(row) for name, row in self.rows.items()}


def _check_cli_stream_bytes(counters, stream, *, d54=False):
    if d54:
        from .d54_harness import check_cli_streams
        check_cli_streams(counters)
    elif stream == 'stdout':
        if counters['stdout_bytes'] > CLI_STDOUT_BYTES:
            raise ContractError('Native stdout protection exhausted')
    elif stream == 'stderr':
        if counters['stderr_bytes'] > MAX_OUTPUT:
            raise ContractError('Native stderr protection exhausted')
    else:
        raise ContractError('Unknown native CLI stream')


async def _stdout_lines(reader, counters, *, d54=False):
    """Bound generic accumulation before extending it; retain D54's reader ABI."""
    if d54:
        while line := await reader.readline():
            counters['stdout_bytes'] += len(line)
            _check_cli_stream_bytes(counters, 'stdout', d54=True)
            yield line
        return
    pending = bytearray()
    while True:
        # One detection byte permits exact-limit EOF while rejecting overflow.
        size = min(65536, max(1, CLI_STDOUT_BYTES - counters['stdout_bytes'] + 1),
                   MAX_MESSAGE - len(pending) + 1)
        chunk = await reader.read(size)
        if not chunk:
            if pending:
                yield bytes(pending)
            return
        counters['stdout_bytes'] += len(chunk)
        _check_cli_stream_bytes(counters, 'stdout')
        offset = 0
        while offset < len(chunk):
            newline = chunk.find(b'\n', offset)
            end = len(chunk) if newline < 0 else newline
            if len(pending) + end - offset > MAX_MESSAGE:
                raise ContractError('Native stdout line protection exhausted')
            pending.extend(chunk[offset:end])
            if newline < 0:
                break
            # The original readline limit excludes the newline byte.
            pending.append(10)
            line = bytes(pending)
            pending.clear()
            yield line
            offset = newline + 1


def claude_command(binary,model,config,*,tool_contract=None,reasoning_effort=None):
    if not model or model.startswith('-') or len(model)>200:raise ContractError('Explicit Claude model required')
    from .d54_harness import contract_identity
    identity=contract_identity(tool_contract)
    if identity is not None:
        from .d54_native_tools import claude_allowed_tools
        allowed=claude_allowed_tools()
    else:allowed=ALLOWED_TOOLS
    if reasoning_effort is not None and (type(reasoning_effort) is not str or reasoning_effort not in ('low','medium','high','xhigh','max')):
        raise ContractError('Explicit supported Claude reasoning effort required')
    result=[str(binary),'-p','--restricted','--tools','',
        '--allowedTools',*allowed,'--strict-mcp-config','--mcp-config',str(config),
        '--setting-sources','','--settings','{"disableAllHooks":true}',
        '--disable-slash-commands','--no-chrome','--no-session-persistence',
        '--input-format','stream-json','--output-format','stream-json','--verbose','--model',model]
    if reasoning_effort is not None:result.extend(['--effort',reasoning_effort])
    return result


def native_initialization(event,model,*,tool_contract=None):
    """Exact model/four-tool MCP boundary; source is only a bounded scope label."""
    def label(value):
        return value if isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,160}',value) else 'unrecognized'
    tools=event.get('tools');servers=event.get('mcp_servers')
    observed=dict(model=label(event.get('model')),
        tools=[label(t) for t in tools[:32]] if isinstance(tools,list) else [],mcp_servers=[])
    if isinstance(servers,list):
        for value in servers[:8]:
            if not isinstance(value,dict):
                observed['mcp_servers'].append({'shape':'unrecognized'});continue
            item=dict(name=label(value.get('name')),status=label(value.get('status')),
                      keys=[label(key) for key in sorted(value)[:8]])
            if 'source' in value:
                source=value['source']
                item['source']=(source if isinstance(source,str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_.:-]{0,63}',source) else 'unrecognized')
            observed['mcp_servers'].append(item)
    from .d54_harness import contract_identity
    if contract_identity(tool_contract) is not None:
        from .d54_native_tools import claude_allowed_tools
        allowed=claude_allowed_tools()
    else:allowed=ALLOWED_TOOLS
    valid_tools=(isinstance(tools,list) and len(tools)==len(allowed)
                 and all(isinstance(t,str) for t in tools) and set(tools)==set(allowed))
    valid_servers=False
    if isinstance(servers,list) and len(servers)==1 and isinstance(servers[0],dict):
        server=servers[0]
        valid_servers=(set(server) in ({'name','status'},{'name','status','source'})
            and server.get('name')=='caesrbench' and server.get('status')=='connected'
            and ('source' not in server or isinstance(server['source'],str)
                 and re.fullmatch(r'[A-Za-z][A-Za-z0-9_.:-]{0,63}',server['source']) is not None))
    return event.get('model')==model and valid_tools and valid_servers,observed


class ClaudeNativeHarness:
    def __init__(self,*,binary,executable_sha256,model='claude-opus-5-5',route='claude',allow_live=False,tool_contract=None,reasoning_effort=None,credential_file=None):
        if route not in ('claude-local','claude'):raise ContractError('Explicit Claude CLI route required')
        from .d54_harness import contract_identity
        contract_identity(tool_contract);self.tool_contract=tool_contract
        if reasoning_effort is not None and (type(reasoning_effort) is not str or reasoning_effort not in ('low','medium','high','xhigh','max')):
            raise ContractError('Explicit supported Claude reasoning effort required')
        self.reasoning_effort=reasoning_effort
        self.binary=Path(binary).absolute();self.executable_sha256=executable_sha256;self.model=model;self.route=route;self.allow_live=allow_live
        self.last_receipt=None
        from .native_api_auth import credential_path
        self.credential_file=credential_path(credential_file)

    def identity(self):
        publication=sys.modules.get('caesrbench.harbor.d54_published_release')
        verified=publication is not None and publication.verified_claude(self.binary,self.executable_sha256)
        if not verified and hashlib.sha256(self.binary.read_bytes()).hexdigest()!=self.executable_sha256:
            raise ContractError('Native CLI executable identity changed')
        result=dict(kind='claude-native-mcp-v1',route=self.route,model=self.model,
            executable_sha256=self.executable_sha256,model_calls_allowed=True,
            tools=list(ALLOWED_TOOLS),authentication_source='explicit_api_key_yaml',
            credential_file=None if self.credential_file is None else str(self.credential_file),
            credential_entry='ANTHROPIC_API_KEY')
        if self.reasoning_effort is not None:result['reasoning_effort']=self.reasoning_effort
        from .d54_harness import contract_identity
        contract=contract_identity(self.tool_contract)
        if contract is not None:
            from .d54_native_tools import claude_allowed_tools
            result.update(tools=list(claude_allowed_tools()),tool_contract=contract)
        return result

    async def run(self,controller,instruction,root,initial):
        from .d54_harness import verify_controller_contract
        verify_controller_contract(controller,self.tool_contract)
        if self.allow_live is not True:raise ContractError('Native model calls require explicit live authorization')
        self.identity()
        from .native_api_auth import claude_environment
        # Only this trusted CLI child receives the selected route credential.
        base={k:os.environ[k] for k in ('PATH','HOME','LANG','LC_ALL','SSL_CERT_FILE','SSL_CERT_DIR') if k in os.environ}
        root=Path(root).absolute()
        if root.resolve()!=root or any(p.is_symlink() for p in (root,*root.parents)):
            raise ContractError('Native CLI requires its canonical controller run directory')
        root.mkdir(parents=True,exist_ok=True,mode=0o700)
        env,auth=claude_environment(root,self.credential_file,parent=base)
        env['ENABLE_TOOL_SEARCH']='false'
        return await self._run(controller,instruction,root,initial,env,auth,claude_command)

    async def _run(self,controller,instruction,root,initial,env,auth,command_builder):
        from .d54_harness import verify_controller_contract,MESSAGE_BYTES
        selected=getattr(self,'tool_contract',None)
        contract=verify_controller_contract(controller,selected)
        max_line=MESSAGE_BYTES if contract is not None else MAX_MESSAGE
        root=Path(root);root.mkdir(parents=True,exist_ok=True)
        broker=DevelopmentMCP(controller,tool_contract=selected);config=root/'native-mcp.json';process=None;workers=[]
        counters=dict(stdout_bytes=0,stderr_bytes=0);initialized=False;started=time.monotonic()
        stdout_statistics = _StdoutStatistics() if contract is None else None
        observed_init=None;failure_code=None;usage=NativeUsage()
        def auth_failure(raw):
            low=raw.lower()
            return any(marker in low for marker in ('authentication_error','invalid oauth token','oauth token has expired','unauthorized','invalid api key'))
        try:
            endpoint=await broker.start()
            fd=os.open(config,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
            with os.fdopen(fd,'w') as stream:json.dump({'mcpServers':{'caesrbench':endpoint}},stream)
            options=dict(tool_contract=selected) if contract is not None else {}
            effort=getattr(self,'reasoning_effort',None)
            if effort is not None:options['reasoning_effort']=effort
            argv=command_builder(self.binary,self.model,config,**options)
            # Absolute installed helper path avoids forwarding PYTHONPATH or any
            # controller environment beyond the explicitly selected CLI env.
            bootstrap='import sys;sys.path.insert(0,sys.argv.pop(1));from caesrbench.harbor.native_cli_process import run;raise SystemExit(run(sys.argv[2],sys.argv[4:],expected_parent=int(sys.argv[1])))'
            argv=[sys.executable,'-B','-c',bootstrap,str(Path(__file__).resolve().parents[2]),str(os.getpid()),str(root/'process.json'),'--',*argv]
            process=await asyncio.create_subprocess_exec(*argv,cwd=root,env=env,start_new_session=True,
                stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,
                limit=max_line if contract is not None else 65536)
            async def send(text):
                event={'type':'user','message':{'role':'user','content':[{'type':'text','text':text}]}}
                process.stdin.write(canonical_bytes(event)+b'\n');await process.stdin.drain()
            await send(instruction+'\n'+'\n'.join(initial))
            async def stdout():
                nonlocal initialized,observed_init,failure_code
                async for line in _stdout_lines(process.stdout, counters, d54=contract is not None):
                    try:
                        _check_cli_stream_bytes(counters, 'stdout', d54=contract is not None)
                        event=json.loads(line)
                    except BaseException:
                        if stdout_statistics is not None: stdout_statistics.observe(len(line))
                        raise
                    if stdout_statistics is not None: stdout_statistics.observe(len(line), event)
                    usage.observe(event)
                    if event.get('type')=='system' and event.get('subtype')=='init':
                        valid_init,observed_init=native_initialization(event,self.model,tool_contract=selected)
                        if initialized or not valid_init:
                            failure_code='native_initialization_mismatch'
                            raise ContractError('Native model/tools/MCP initialization mismatch')
                        initialized=True;broker.enabled=True
                    if event.get('type')=='result':
                        if event.get('is_error') or not controller.accepted_event.is_set():
                            failure_code=('model_server_authentication_failed' if auth_failure(line.decode()) else 'native_result_without_acceptance')
                            raise ContractError(failure_code)
                        return
            async def stderr():
                nonlocal failure_code
                while chunk:=await process.stderr.read(65536):
                    counters['stderr_bytes']+=len(chunk)
                    if auth_failure(chunk.decode(errors='replace')):failure_code='model_server_authentication_failed'
                    _check_cli_stream_bytes(counters, 'stderr', d54=contract is not None)
            def check_controller_failure():
                nonlocal failure_code
                if getattr(controller,'failure',None) is not None:
                    failure_code=('d54_controller_failure' if contract is not None else 'controller_failure')
                    raise ContractError('Controller reported a fatal tool/transport failure')
            async def fatal():
                await failure_event(controller).wait()
                check_controller_failure()
            async def notices():
                while not controller.accepted_event.is_set():
                    check_controller_failure()
                    await asyncio.sleep(min(1,max(.01,controller.remaining())))
                    check_controller_failure()
                    for note in controller.notices():await send(note)
                    if controller.remaining()<=0:raise TimeoutError('Fixed native development deadline expired')
            out_task=asyncio.create_task(stdout());err_task=asyncio.create_task(stderr())
            notice_task=asyncio.create_task(notices());exit_task=asyncio.create_task(process.wait())
            accepted_task=asyncio.create_task(controller.accepted_event.wait())
            workers=[out_task,err_task,notice_task,exit_task,accepted_task,asyncio.create_task(fatal())]
            async with asyncio.timeout(controller.remaining()):
                while not controller.accepted_event.is_set():
                    done,_=await asyncio.wait(workers,return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                        if controller.accepted_event.is_set():break
                        if task in (exit_task,out_task):raise ContractError('Native CLI stopped before acceptance')
                        workers.remove(task)
            check_controller_failure()
            if not initialized:raise ContractError('No validated native initialization')
        except BaseException as exc:
            if contract is not None and failure_code is None:
                failure_code=getattr(exc,'code',type(exc).__name__)
            raise
        finally:
            async def cleanup():
                try:
                    if process is not None:
                        try:os.killpg(process.pid,signal.SIGTERM)
                        except ProcessLookupError:pass
                        try:await asyncio.wait_for(process.wait(),timeout=8)
                        except asyncio.TimeoutError:
                            try:os.killpg(process.pid,signal.SIGKILL)
                            except ProcessLookupError:pass
                            await process.wait()
                        # Also stop descendants after the leader exits normally.
                        try:os.killpg(process.pid,signal.SIGKILL)
                        except ProcessLookupError:pass
                    for task in workers:
                        if not task.done():task.cancel()
                    if workers:await asyncio.gather(*workers,return_exceptions=True)
                    await broker.close()
                finally:
                    config.unlink(missing_ok=True)
                process_receipt=None
                if process is not None:
                    path=root/'process.json'
                    if path.is_file() and path.stat().st_size<65536:
                        process_receipt=json.loads(path.read_bytes())
                    if (not process_receipt or process_receipt.get('cleanup_confirmed') is not True
                            or process_receipt.get('expected_parent_pid')!=os.getpid()
                            or process_receipt.get('parent_death_signal')!='SIGTERM'):
                        raise ContractError('Native CLI descendant cleanup is unconfirmed')
                self.last_receipt=dict(schema='harbor-native-cli-v1',route=self.route,model=self.model,
                    executable_sha256=self.executable_sha256,initialized=initialized,
                    elapsed_seconds=time.monotonic()-started,exit_code=None if process is None else process.returncode,
                    child_reaped=process is not None and process.returncode is not None,
                    authentication=auth,process_cleanup=process_receipt,observed_init=observed_init,failure_code=failure_code,
                    first_failure=getattr(controller,'first_failure',None),usage=usage.receipt(),**counters,
                    **(dict(cli_stdout_limit_bytes=CLI_STDOUT_BYTES,stdout_statistics=stdout_statistics.receipt())
                       if stdout_statistics is not None else {}))
                if contract is not None:self.last_receipt['tool_contract']=contract
                if getattr(self,'reasoning_effort',None) is not None:self.last_receipt['reasoning_effort']=self.reasoning_effort
                (root/'harness.json').write_bytes(canonical_bytes(self.last_receipt)+b'\n')
            # Repeated parent cancellation cannot detach the owned child during
            # its TERM/KILL/reap sequence. Re-raise only after this same cleanup.
            cleanup_task=asyncio.create_task(cleanup());cancelled=None
            while True:
                try:
                    await asyncio.shield(cleanup_task)
                    break
                except asyncio.CancelledError as exc:
                    cancelled=exc
                    if cleanup_task.done():
                        cleanup_task.result()
                        break
            if cancelled is not None:raise cancelled
