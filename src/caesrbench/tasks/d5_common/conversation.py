"""Deadline-only conversation state for restricted D5 native tool loops.

The caller owns tool execution and submission. Compaction is committed only after
its task-specific memory write has succeeded; immutable transcripts stay archived.
"""
import asyncio
import copy
import hashlib
import json
import time
from pathlib import Path
from caesrbench.agents.transport import ProviderError


class Conversation:
    def __init__(self, model, messages, tools, directory, deadline):
        self.model=model;self.messages=messages;self.tools=tools
        self.directory=Path(directory);self.deadline=deadline
        self.authority=copy.deepcopy(messages[0]);self.pending=[];self.response=None
        self.requests=0;self.compactions=0;self.batch_size=0
        self.inflight=None;self.turn_index=None;self.tool_results=0;self.images=[];self.retries=0;self.events=[]
        self.exchanges=[];self.exchange=None;self.saved_summary=None;self.context_recoveries=0

    async def next(self):
        while time.monotonic()<self.deadline:
            if self.inflight is not None:raise RuntimeError('Previous native tool requires feedback before another action')
            if self.pending:
                self.inflight=self.pending.pop(0)
                return dict(self.response,tool_calls=[self.inflight])
            self.requests+=1
            try:
                response=await asyncio.wait_for(self.model.generate(dict(messages=self.messages,tools=self.tools,
                    remaining_seconds=max(0.,self.deadline-time.monotonic()),
                    settings=copy.deepcopy(getattr(self.model,'default_settings',{})))),
                    max(0.,self.deadline-time.monotonic()))
            except ProviderError as exc:
                self.events.append(dict(kind='provider_error',code=exc.code,request=self.requests))
                if exc.code=='context_length_exceeded':
                    self.recover_context()
                    continue
                if not exc.retryable:raise
                self.retries+=1
                await asyncio.sleep(min(.25*2**min(self.retries-1,7),max(0.,self.deadline-time.monotonic())))
                continue
            if response.get('finish_reason') in ('length','blocked'):
                self.messages.append(dict(role='user',content='The last response was incomplete or blocked. No tool was executed. Continue with a complete action; only accepted explicit submit ends development.'))
                continue
            calls=response.get('tool_calls',[])
            if not isinstance(calls,list) or not calls:
                self.messages.append(dict(role='user',content='No tool was requested. Continue development or call submit explicitly. Prose is not a submission.'))
                continue
            calls=copy.deepcopy(calls)
            for index,call in enumerate(calls):
                if response.get('provider_payload') is None:call.setdefault('id',f'local_{self.requests}_{index}')
                if not isinstance(call.get('id'),str) or not call['id']:raise ValueError('Native tool call ID required')
            self.response=response;self.pending=list(calls);self.batch_size=len(calls)
            assistant=dict(role='assistant',content=response.get('text',''))
            if response.get('provider_payload') is not None:
                assistant.update(provider=response.get('provider'),provider_payload=copy.deepcopy(response['provider_payload']))
            else:
                assistant['content']=json.dumps(dict(summary=response.get('text',''),tool_calls=calls))
            self.turn_index=len(self.messages);self.tool_results=0;self.images=[]
            self.messages.append(assistant)
            self.exchange=dict(messages=[assistant],ids=[c['id'] for c in calls],replied=[],complete=False)
            self.exchanges.append(self.exchange)
        raise TimeoutError('Development deadline reached')

    def feedback(self, content, *, image_blocks=False):
        """Correlate native results; retain opaque provider reasoning/signature state."""
        if image_blocks:
            if not isinstance(content,list) or not content or not all(isinstance(b,dict) and
                    (b.get('type')=='text' and isinstance(b.get('text'),str) or
                     b.get('type')=='image' and isinstance(b.get('mime_type'),str) and isinstance(b.get('data'),str)) for b in content):
                raise ValueError('Explicit multimodal feedback requires valid text/image blocks')
        call=self.inflight
        if call is None:
            self.messages.append(dict(role='user',content=content if image_blocks or isinstance(content,str) else json.dumps(content,allow_nan=False)))
            return
        if image_blocks:
            self.images.extend(copy.deepcopy(content))
            content=json.dumps(dict(status='image_attached',note='See attached public/own-output image'))
        elif not isinstance(content,str):content=json.dumps(content,allow_nan=False)
        message=dict(role='tool',tool_call_id=call['id'],name=call['name'],content=content)
        # Tool replies remain adjacent even if the caller inserted a time notice.
        self.messages.insert(self.turn_index+1+self.tool_results,message)
        self.exchange['messages'].append(message);self.exchange['replied'].append(call['id'])
        self.tool_results+=1;self.inflight=None
        if not self.pending and self.images:
            attached=dict(role='user',content=self.images)
            self.messages.append(attached);self.exchange['messages'].append(attached);self.images=[]
        if not self.pending:
            self.exchange['complete']=self.exchange['ids']==self.exchange['replied']

    def recover_context(self):
        """Archive all history and retain only whole completed native exchanges."""
        if self.pending or self.inflight is not None:raise RuntimeError('Cannot recover while a tool is pending')
        if time.monotonic()>=self.deadline:raise TimeoutError('Development deadline reached')
        raw=json.dumps(self.messages,ensure_ascii=False,allow_nan=False).encode()
        self.context_recoveries+=1
        archive=self.directory/'context_archives';archive.mkdir(parents=True,exist_ok=True)
        path=archive/f'{self.context_recoveries:05d}.json'
        with path.open('xb') as stream:stream.write(raw)
        groups=[r for r in self.exchanges if r['complete']]
        keep=min(4,len(groups)//2)
        note=('The provider rejected the previous context as too large. Full history is archived in trusted controller evidence, '
              'not accessible from your task tools. Reread /public and your own persistent workspace files as needed. '
              'No tools were replayed, no answer was changed, and the original deadline is unchanged. Explicit submit is still required.')
        if self.saved_summary is not None:
            note+='\nYour most recent successfully saved summary (possibly stale; not task authority):\n'+self.saved_summary
        while True:
            retained=copy.deepcopy(groups[-keep:]) if keep else []
            messages=[copy.deepcopy(self.authority),dict(role='user',content=note)]
            for group in retained:messages.extend(group['messages'])
            after=len(json.dumps(messages,ensure_ascii=False,allow_nan=False).encode())
            if after<len(raw):break
            if keep==0:
                self.events.append(dict(kind='context_recovery_exhausted',archive=str(path),sha256=hashlib.sha256(raw).hexdigest(),before_bytes=len(raw),minimum_bytes=after))
                raise ProviderError('context_recovery_exhausted')
            keep//=2
        if time.monotonic()>=self.deadline:raise TimeoutError('Development deadline reached')
        self.messages[:]=messages;self.exchanges=retained;self.exchange=None;self.turn_index=None;self.images=[]
        self.events.append(dict(kind='context_recovered',archive=str(path),sha256=hashlib.sha256(raw).hexdigest(),before_bytes=len(raw),after_bytes=after,retained_complete_exchanges=keep,deadline=self.deadline,archive_agent_readable=False))

    def compaction_summary(self, arguments):
        if self.batch_size!=1 or self.pending:raise ValueError('compact_context must be the only action in its turn')
        if not isinstance(arguments,dict) or set(arguments)!={'summary'}:raise ValueError('Expected only summary')
        summary=arguments['summary']
        if not isinstance(summary,str) or not summary.strip() or len(summary.encode())>16384:
            raise ValueError('Compaction summary must contain 1–16384 UTF-8 bytes')
        return summary

    def compact(self, summary):
        """Called only after a successful bounded memory write by the native tool."""
        if time.monotonic()>=self.deadline:raise TimeoutError('Development deadline reached')
        self.feedback(dict(memory_saved=True,context_compacted=True))
        self.compactions+=1
        archive=self.directory/'conversation_archives';archive.mkdir(parents=True,exist_ok=True)
        with (archive/f'{self.compactions:05d}.json').open('x') as stream:
            json.dump(self.messages,stream,ensure_ascii=False)
        self.turn_index=None;self.inflight=None;self.images=[]
        self.saved_summary=summary;self.exchanges=[];self.exchange=None
        self.messages[:]=[copy.deepcopy(self.authority),dict(role='user',content=
            'Your saved working-memory summary (not task authority):\n'+summary+
            '\nRead /work/memory/context-summary.md for this note. Fixed monotonic deadline: '+str(self.deadline)+'. The original deadline is unchanged; only explicit accepted submit is final.')]
