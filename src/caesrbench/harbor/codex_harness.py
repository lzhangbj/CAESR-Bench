"""Native Codex app-server loop using only CaesrBench dynamic remote tools.

Protocol: https://learn.chatgpt.com/docs/app-server; locally checked against
codex-cli 0.166.0's experimental JSON schema. No one-action JSON adapter.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import time

from .tool_errors import call_tool
from .development_run import TOOLS
from .native_harness import MAX_MESSAGE, MAX_OUTPUT
from .schema import ContractError, canonical_bytes, digest


def dynamic_tools(controller=None):
    from .d54_harness import refuse_codex
    refuse_codex(controller)
    from .c3_agent_tools import native_tools
    return [dict(type="namespace", name="caesrbench", description="Isolated benchmark task tools",
                 tools=[dict(type="function", **tool) for tool in native_tools(controller)])]


def content_items(content):
    result=[]
    for item in content:
        if item.get("type")=="text":
            result.append(dict(type="inputText",text=item["text"]))
        elif item.get("type")=="image" and item.get("mimeType")=="image/png":
            result.append(dict(type="inputImage",imageUrl="data:image/png;base64,"+item["data"]))
        else:
            raise ContractError("Unsupported native Codex tool output")
    return result


class CodexNativeHarness:
    def __init__(self, *, binary, executable_sha256, model, reasoning_effort,
                 credential_file, route="codex", allow_live=False, credential_key="OPENAI_API_KEY"):
        if route!="codex" or not isinstance(model,str) or not model or model.startswith("-"):
            raise ContractError("Explicit Codex model and route required")
        if reasoning_effort not in ("low","medium","high","xhigh"):
            raise ContractError("Explicit supported Codex reasoning effort required")
        self.binary=Path(binary).absolute();self.executable_sha256=executable_sha256
        self.model=model;self.reasoning_effort=reasoning_effort
        self.credential_file=Path(credential_file).absolute();self.route=route;self.allow_live=allow_live
        self.last_receipt=None
        import re
        if type(credential_key) is not str or not re.fullmatch(r'[A-Z][A-Z0-9_]*',credential_key):
            raise ContractError('Explicit Codex API-key entry name required')
        self.credential_key=credential_key

    def identity(self):
        if hashlib.sha256(self.binary.read_bytes()).hexdigest()!=self.executable_sha256:
            raise ContractError("Native Codex executable identity changed")
        return dict(kind="codex-native-dynamic-v1", route=self.route, model=self.model,
                    reasoning_effort=self.reasoning_effort, executable_sha256=self.executable_sha256,
                    model_calls_allowed=True, tools_sha256=digest(dynamic_tools()),
                    authentication_source="explicit_api_key_yaml",credential_file=str(self.credential_file),
                    credential_entry=self.credential_key)

    async def run(self,controller,instruction,root,initial):
        from .d54_harness import refuse_codex
        refuse_codex(controller)
        if self.allow_live is not True:
            raise ContractError("Native model calls require explicit live authorization")
        self.identity()
        from caesrbench.agents.providers.codex_account import command
        from .native_api_auth import provider_credentials, scoped_environment
        root=Path(root)
        # Only the trusted app-server gets external login params over stdin.
        # No credential contents, account identifiers or raw RPC bodies are saved.
        key,endpoint=provider_credentials(self.credential_file,'openai',key_name=self.credential_key)
        login=dict(type='apiKey',apiKey=key)
        env=scoped_environment(root,'openai')
        argv=command(self.binary)
        if endpoint is not None:
            argv += ['-c','model_providers.openai.base_url='+json.dumps(endpoint)]
        await self._run(controller,instruction,root,initial,env,argv,login)

    async def _run(self,controller,instruction,root,initial,env,argv,login):
        from .d54_harness import refuse_codex
        refuse_codex(controller)
        root=Path(root);root.mkdir(parents=True,exist_ok=True)
        process=None;workers=[];pending={};next_id=0;lock=asyncio.Lock()
        events=asyncio.Queue(maxsize=1024);calls=set();initialized=False
        counters=dict(stdout_bytes=0,stderr_bytes=0);started=time.monotonic()
        thread_id=None;turn_id=None;usage=None;failure=None;ready=asyncio.Event()
        async def send(value):
            raw=canonical_bytes(value)+b"\n"
            if len(raw)>MAX_OUTPUT:raise ContractError("Native Codex input protection exhausted")
            async with lock:
                process.stdin.write(raw);await process.stdin.drain()
        async def rpc(method,params):
            nonlocal next_id
            next_id+=1;identity=next_id
            future=asyncio.get_running_loop().create_future();pending[identity]=future
            try:
                await send(dict(id=identity,method=method,params=params))
                return await future
            finally:pending.pop(identity,None)
        async def stdout():
            nonlocal usage,failure
            try:
                while line:=await process.stdout.readline():
                    counters["stdout_bytes"]+=len(line)
                    if counters["stdout_bytes"]>MAX_OUTPUT:raise ContractError("Native Codex stdout protection exhausted")
                    event=json.loads(line);canonical_bytes(event)
                    if not isinstance(event,dict):raise ContractError("Native Codex RPC object required")
                    if "method" not in event:
                        identity=event.get("id")
                        if type(identity) is not int or identity not in pending:
                            raise ContractError("Unexpected native Codex response identity")
                        future=pending[identity]
                        if future.done():raise ContractError("Duplicate native Codex response")
                        if "error" in event:
                            error=event["error"];data=error.get("data",{}) if isinstance(error,dict) else {}
                            data=data if isinstance(data,dict) else {}
                            failure=("model_server_authentication_failed" if data.get("httpStatusCode") in (401,403)
                                     or data.get("codexErrorInfo")=="unauthorized" else "native_rpc_error")
                            future.set_exception(ContractError(failure))
                        else:future.set_result(event.get("result"))
                        continue
                    method=event["method"];params=event.get("params",{})
                    if method=="thread/tokenUsage/updated":
                        raw=params.get("tokenUsage",{}).get("total",{})
                        fields=("inputTokens","cachedInputTokens","outputTokens")
                        values=[raw.get(key) for key in fields]
                        if (params.get("threadId")==thread_id and all(type(v) is int and 0<=v<2**63 for v in values)
                                and values[1]<=values[0]):
                            usage=dict(n_input_tokens=values[0],n_cache_tokens=values[1],n_output_tokens=values[2],
                                       cache_creation_input_tokens=None)
                    # No raw reasoning, message, prompt, image or auth event is retained.
                    if "id" in event or method in ("turn/completed","error","item/started"):
                        events.put_nowait(event)
                raise ContractError("Native Codex stopped before acceptance")
            except BaseException as exc:
                for future in pending.values():
                    if not future.done():future.set_exception(exc)
                raise
        async def stderr():
            while chunk:=await process.stderr.read(65536):
                counters["stderr_bytes"]+=len(chunk)
                if counters["stderr_bytes"]>MAX_OUTPUT:raise ContractError("Native Codex stderr protection exhausted")
        async def notices():
            await ready.wait()
            while not controller.accepted_event.is_set():
                await asyncio.sleep(min(1,max(.01,controller.remaining())))
                notes=controller.notices()
                if notes:
                    result=await rpc("turn/steer",dict(threadId=thread_id,expectedTurnId=turn_id,
                        input=[dict(type="text",text="\n".join(notes))]))
                    if not isinstance(result,dict) or result.get("turnId")!=turn_id:
                        raise ContractError("Native Codex notice changed active turn")
                if controller.remaining()<=0:raise TimeoutError("Fixed native development deadline expired")
        async def drive():
            nonlocal initialized,thread_id,turn_id
            from .c3_agent_tools import mode_for, ONLINE_SUBMIT
            completion=ONLINE_SUBMIT if mode_for(controller)=="online" else "Follow the task instructions; end by explicit submit. Prose is not a submission."
            await rpc("initialize",dict(clientInfo=dict(name="caesrbench-native",version="1"),
                                        capabilities=dict(experimentalApi=True)))
            await send(dict(method="initialized",params={}))
            if login is not None:
                auth=await rpc("account/login/start",login)
                if auth!={'type':'apiKey'}:
                    raise ContractError('Native Codex did not select explicit API-key authentication')
            thread=await rpc("thread/start",dict(model=self.model,modelProvider="openai",allowProviderModelFallback=False,
                cwd=str(root),approvalPolicy="never",sandbox="read-only",ephemeral=True,environments=[],
                dynamicTools=dynamic_tools(controller),config=dict(model_reasoning_effort=self.reasoning_effort),
                baseInstructions="You are the native coding agent for a benchmark. Use only the caesrbench remote task tools. "
                +completion))
            if (not isinstance(thread,dict) or thread.get("model")!=self.model
                    or thread.get("reasoningEffort")!=self.reasoning_effort or thread.get("modelProvider")!="openai"
                    or thread.get("approvalPolicy")!="never" or thread.get("instructionSources")
                    or thread.get("sandbox")!={"type":"readOnly","networkAccess":False}):
                raise ContractError("Native Codex model, effort or tool environment mismatch")
            thread_id=thread.get("thread",{}).get("id")
            if not isinstance(thread_id,str) or not thread_id:raise ContractError("Missing native Codex thread")
            turn=await rpc("turn/start",dict(threadId=thread_id,model=self.model,effort=self.reasoning_effort,
                environments=[],input=[dict(type="text",text=instruction+"\n"+"\n".join(initial))]))
            turn_id=turn.get("turn",{}).get("id") if isinstance(turn,dict) else None
            if not isinstance(turn_id,str) or not turn_id:raise ContractError("Missing native Codex turn")
            initialized=True;ready.set()
            while not controller.accepted_event.is_set():
                event=await events.get();method=event["method"];params=event.get("params",{})
                if method=="item/tool/call" and "id" in event:
                    identity=event["id"];call=params.get("callId")
                    if (type(identity) not in (int,str) or params.get("threadId")!=thread_id
                            or params.get("turnId")!=turn_id or params.get("namespace")!="caesrbench"
                            or not isinstance(call,str) or not 0<len(call)<=256 or call in calls
                            or len(calls)>=10000):
                        raise ContractError("Native Codex tool identity mismatch or replay")
                    calls.add(call)
                    content,is_error=await call_tool(controller,params.get("tool"),params.get("arguments",{}))
                    await send(dict(id=identity,result=dict(contentItems=content_items(content),success=not is_error)))
                elif "id" in event:
                    raise ContractError("Unexpected native Codex server request")
                elif method=="item/started":
                    kind=params.get("item",{}).get("type")
                    if kind not in ("agentMessage","userMessage","reasoning","contextCompaction","dynamicToolCall"):
                        raise ContractError("Unexpected native Codex builtin tool")
                elif method in ("turn/completed","error"):
                    raise ContractError("Native Codex turn ended without accepted submission")
        try:
            bootstrap="import sys;sys.path.insert(0,sys.argv.pop(1));from caesrbench.harbor.native_cli_process import run;raise SystemExit(run(sys.argv[2],sys.argv[4:],expected_parent=int(sys.argv[1])))"
            wrapped=[sys.executable,"-B","-c",bootstrap,str(Path(__file__).resolve().parents[2]),str(os.getpid()),str(root/"process.json"),"--",*argv]
            process=await asyncio.create_subprocess_exec(*wrapped,cwd=root,env=env,start_new_session=True,
                stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,limit=MAX_MESSAGE)
            reader=asyncio.create_task(stdout());errors=asyncio.create_task(stderr());runner=asyncio.create_task(drive())
            workers.extend((reader,errors,runner,asyncio.create_task(notices())))
            async with asyncio.timeout(controller.remaining()):
                while not runner.done():
                    done,_=await asyncio.wait(tuple(workers),return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                        if task is not runner and not controller.accepted_event.is_set():
                            raise ContractError("Native Codex worker exited before acceptance")
                runner.result()
            if not initialized or not controller.accepted_event.is_set():
                raise ContractError("No native Codex acceptance")
        except BaseException as exc:
            failure=failure or type(exc).__name__;raise
        finally:
            async def cleanup():
                if process is not None:
                    try:os.killpg(process.pid,signal.SIGTERM)
                    except ProcessLookupError:pass
                    try:await asyncio.wait_for(process.wait(),8)
                    except asyncio.TimeoutError:
                        try:os.killpg(process.pid,signal.SIGKILL)
                        except ProcessLookupError:pass
                        await process.wait()
                for task in workers:
                    if not task.done():task.cancel()
                await asyncio.gather(*workers,return_exceptions=True)
                path=root/"process.json";owned=json.loads(path.read_bytes()) if path.is_file() and path.stat().st_size<65536 else None
                if process is not None and (not owned or owned.get("cleanup_confirmed") is not True
                        or owned.get("expected_parent_pid")!=os.getpid() or owned.get("parent_death_signal")!="SIGTERM"):
                    raise ContractError("Native Codex descendant cleanup is unconfirmed")
                measured=dict(schema="harbor-native-usage-v1",complete=False,source="observed_thread_token_usage",
                    totals=usage,model_usage=None,cost_usd=None,provider_api_calls=None,issues=[])
                self.last_receipt=dict(schema="harbor-native-codex-v1",route=self.route,model=self.model,
                    reasoning_effort=self.reasoning_effort,executable_sha256=self.executable_sha256,
                    initialized=initialized,elapsed_seconds=time.monotonic()-started,failure_code=failure,
                    first_failure=getattr(controller,'first_failure',None),
                    child_reaped=process is not None and process.returncode is not None,process_cleanup=owned,
                    authentication_source="explicit_api_key_yaml" if login is not None else "model_free_fixture",
                    credential_file=str(self.credential_file) if login is not None else None,
                    credential_entry=self.credential_key if login is not None else None,
                    tool_calls=len(calls),usage=measured,**counters)
                (root/"harness.json").write_bytes(canonical_bytes(self.last_receipt)+b"\n")
            task=asyncio.create_task(cleanup());cancelled=None
            while True:
                try:await asyncio.shield(task);break
                except asyncio.CancelledError as exc:
                    cancelled=exc
                    if task.done():task.result();break
            if cancelled is not None:raise cancelled
