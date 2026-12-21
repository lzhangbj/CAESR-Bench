"""Existing exact hosted-model routes on the shared isolated development lease.

Claude and Codex retain their native loops. Other registered hosted models use
the existing ControlledAgent, including its explicit submission and agent-owned
compaction. This module never changes the official provider/model registry.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import time

from .schema import ContractError, canonical_bytes, digest
from .tool_errors import call_tool


class HostedDevelopmentHarness:
    def __init__(self, *, provider, model, reasoning_effort, credential_file, allow_live=False, tool_contract=None):
        from .d54_harness import contract_identity
        contract_identity(tool_contract);self.tool_contract=tool_contract
        from caesrbench.agents.hosted import hosted_config, hosted_settings
        self.config=hosted_config(provider,model)
        self.settings=hosted_settings(provider,model,reasoning_effort)
        self.requested_model=model;self.model=self.config.model_id
        self.route=provider;self.reasoning_effort=reasoning_effort
        self.credential_file=Path(credential_file).absolute();self.allow_live=allow_live;self.last_receipt=None

    def identity(self):
        from caesrbench.agents.hosted import hosted_config,hosted_settings
        from caesrbench.agents.common_tools import TOOLS
        if (hosted_config(self.route,self.requested_model)!=self.config
                or hosted_settings(self.route,self.requested_model,self.reasoning_effort)!=self.settings):
            raise ContractError('Hosted model configuration changed')
        result=dict(kind='hosted-controlled-development-v1',route=self.route,model=self.model,
            requested_model=self.requested_model,reasoning_effort=self.reasoning_effort,
            endpoint=self.config.endpoint,credential_file=str(self.credential_file),
            authentication_source='explicit_provider_key_file',model_calls_allowed=True,
            tools_sha256=digest([tool for tool in TOOLS if tool['name']!='public_check']),settings=self.settings,
            provider_fallback=False,model_fallback=False)
        from .d54_harness import contract_identity
        contract=contract_identity(self.tool_contract)
        if contract is not None:
            from .d54_native_tools import hosted_tools
            result.update(tools_sha256=digest(hosted_tools()),tool_contract=contract)
        return result

    async def run(self,controller,instruction,root,initial):
        from .d54_harness import verify_controller_contract
        verify_controller_contract(controller,self.tool_contract)
        if self.allow_live is not True:raise ContractError('Hosted model calls require explicit live authorization')
        self.identity()
        from caesrbench.agents.hosted import create_hosted_model
        model,settings=create_hosted_model(self.route,self.requested_model,self.reasoning_effort,
            self.credential_file,allow_live=True,max_requests=None)
        await self._run(controller,instruction,root,initial,model,settings)

    async def _run(self,controller,instruction,root,initial,model,settings):
        from caesrbench.agents.controlled import ControlledAgent
        from caesrbench.agents.common_tools import TOOLS
        from .d54_harness import verify_controller_contract,D54ControlledAgent,decode_content
        from .d54_shell_controller import D54ShellDevelopmentController
        contract=verify_controller_contract(controller,getattr(self,'tool_contract',None))
        root=Path(root);root.mkdir(parents=True,exist_ok=True)
        from .c3_agent_tools import hosted_tools,mode_for,ONLINE_GUIDANCE
        if contract is not None:
            agent=D54ControlledAgent(model,settings=settings)
            tools=agent.tools;mode=None
            # The task-owned provider supplies the authenticated original task
            # instruction; no generic terminal/repository guidance is injected.
            agent.messages=[dict(role='system',content=instruction)]
        else:
            mode=mode_for(controller);tools=hosted_tools(controller)
            from .d54_shell_controller import D54ShellDevelopmentController,D54ShellControlledAgent,hosted_tools as d54_shell_tools
            if type(controller) is D54ShellDevelopmentController:tools=d54_shell_tools()
            agent_class=D54ShellControlledAgent if type(controller) is D54ShellDevelopmentController else ControlledAgent
            agent=agent_class(model,settings=settings,max_requests=None,max_context_bytes=None,
                max_retries=0,explicit_submission=True,tools=tools)
            if type(controller) is D54ShellDevelopmentController:agent.messages=[dict(role='system',content=instruction)]
            elif mode=='online':agent.messages=[dict(role='system',content=ONLINE_GUIDANCE)]
        started=time.monotonic();failure=None;feedback=None;first=True
        # The actual controller is the sole clock owner. The loop uses its
        # immutable absolute deadline, including retries/compaction/time queries.
        deadline=controller.session.deadline.end
        try:
            async with asyncio.timeout(controller.remaining()):
                while not controller.accepted_event.is_set():
                    context=dict(instruction=instruction,development_seconds=3600,
                        remaining_seconds=controller.remaining(),deadline_monotonic=deadline,
                        periodic_time_only=True,time_notice_owner='controller',
                        notices=list(initial) if first else controller.notices(),
                        available_tools=[tool['name'] for tool in tools])
                    first=False
                    action=await agent.next_action(context,feedback)
                    kind=action.get('type')
                    if contract is not None:
                        if kind!='d54_tool':
                            raise ContractError('D54 hosted route cannot execute generic repository/shell actions')
                        content,is_error=await call_tool(controller,action['name'],action['arguments'])
                        feedback,notices=decode_content(content)
                        agent.pending_notices.extend(notices)
                        if action['name']=='submit' and type(feedback) is dict and feedback.get('accepted') is True:
                            agent.submission_accepted(feedback)
                            if not controller.accepted_event.is_set():raise ContractError('D54 hosted acceptance event differs')
                        elif controller.accepted_event.is_set():
                            raise ContractError('D54 hosted acceptance requires explicit successful submit')
                    elif kind=='d54_shell_image' and type(controller) is D54ShellDevelopmentController:
                        content,is_error=await call_tool(controller,'read_image',dict(path=action['path']))
                        item=content[0]
                        if is_error:
                            feedback=dict(exit_code=1,stdout=item['text'],stderr='Repair the image input within the unchanged deadline.')
                            if controller.session.deadline.end!=deadline:raise ContractError('Hosted development deadline changed')
                            continue
                        if item.get('type')!='image' or item.get('mimeType')!='image/png':
                            raise ContractError('D54 isolated image tool returned no PNG')
                        feedback=dict(exit_code=0,stderr='',stdout=json.dumps(dict(mime_type='image/png',data=item['data'],
                            inspection=dict(path=action['path'],source_preserved=True,adaptation='none'))))
                        agent.pending_notices.extend(row['text'] for row in content[1:] if row.get('type')=='text')
                    elif kind=='exec':
                        content,is_error=await call_tool(controller,'exec',dict(argv=action['argv'],seconds=controller.remaining()))
                        feedback=json.loads(content[0]['text'])
                        agent.pending_notices.extend(item['text'] for item in content[1:] if item.get('type')=='text')
                    elif kind=='finish' and action.get('explicit') is True:
                        content,is_error=await call_tool(controller,'submit',{})
                        report=json.loads(content[0]['text'])
                        if report.get('accepted') is True:
                            agent.submission_accepted(report)
                            if not controller.accepted_event.is_set():raise ContractError('Hosted acceptance event differs')
                        else:
                            feedback=dict(exit_code=1,stdout=json.dumps(report),stderr='Submission rejected; repair within original deadline')
                        agent.pending_notices.extend(item['text'] for item in content[1:] if item.get('type')=='text')
                    else:
                        raise ContractError('Hosted development ended without accepted explicit submission')
                    if controller.session.deadline.end!=deadline:raise ContractError('Hosted development deadline changed')
        except BaseException as exc:
            failure=getattr(exc,'code',type(exc).__name__);raise
        finally:
            agent.freeze()
            responses=sum(e.get('kind')=='model_response' for e in agent.events)
            known=agent.usage_known and responses>0
            totals=(dict(n_input_tokens=agent.input_tokens,n_output_tokens=agent.output_tokens,
                         n_cache_tokens=None,cache_creation_input_tokens=None) if known else None)
            # API transports may be cancelled before receiving a usage report;
            # retain observed totals without presenting them as complete billing.
            measured=dict(schema='harbor-native-usage-v1',complete=False,source='observed_hosted_responses',
                totals=totals,model_usage=None,cost_usd=None,provider_api_calls=None,generation_attempts=agent.requests,
                observed_responses=responses,
                provider_cancellation_confirmed=None,issues=[])
            self.last_receipt=dict(schema='harbor-hosted-development-v1',route=self.route,model=self.model,
                reasoning_effort=self.reasoning_effort,elapsed_seconds=time.monotonic()-started,
                failure_code=failure,first_failure=getattr(controller,'first_failure',None),initialized=responses>0,
                authentication_source='explicit_provider_key_file' if getattr(model,'is_live',False) else 'model_free_fixture',
                requests=agent.requests,retries=agent.retries,compactions=len(agent.compactions),
                accepted=controller.accepted_event.is_set(),deadline_reset=False,usage=measured)
            if contract is not None:self.last_receipt['tool_contract']=contract
            (root/'harness.json').write_bytes(canonical_bytes(self.last_receipt)+b'\n')
