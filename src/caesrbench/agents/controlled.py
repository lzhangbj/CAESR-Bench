"""Task-independent controlled coding loop, adapted to the session action protocol."""
import asyncio
import base64
import hashlib
import json
import math
import time

from caesrbench.agents.common_tools import TOOLS,compile_action
from caesrbench.agents.transport import ProviderError
from caesrbench.perception.png import MAX_IMAGE_BYTES, MAX_IMAGE_BASE64, decode_rgb_png
from caesrbench.runtime.agent_time import AgentTimeBudget

TOOL_FEEDBACK_BYTES = 65536
TOOL_FEEDBACK_EXCERPT_CHARS = 12000

class ControlledAgent:
    def __init__(self,model,*,settings=None,max_requests=64,max_context_bytes=512*1024,
                 max_retries=2,image_helper=None,explicit_submission=False,tools=None,action_compiler=None):
        if max_requests is not None and (type(max_requests) is not int or not 1<=max_requests<=256):raise ValueError('request limit')
        if max_context_bytes is not None and (type(max_context_bytes) is not int or not 1024<=max_context_bytes<=4*1024*1024):raise ValueError('context limit')
        if max_retries is not None and (type(max_retries) is not int or not 0<=max_retries<=3):raise ValueError('retry limit')
        self.tools = TOOLS if tools is None else tools
        self.action_compiler = compile_action if action_compiler is None else action_compiler
        self.model=model;self.settings=settings if settings is not None else {'max_output_tokens':4096}
        self.explicit_submission=explicit_submission
        self.max_requests=max_requests;self.max_context_bytes=max_context_bytes;self.max_retries=max_retries
        self.image_helper=image_helper;self.messages=[];self.pending=[];self.inflight=None;self.completed={}
        self.requests=0;self.retries=0;self.events=[];self.stopped=False
        self.extra_images=[]
        self.pending_notices=[]
        self.finalization_notice_sent=False
        self.time_budget=None
        self.input_tokens=0;self.output_tokens=0;self.usage_known=True
        self.compactions=[];self.compaction_pending=None
        self.batch_size=0
        self.recovery=None
        self.rejected_tool_ids=set()
        self.rejected_turn_recoveries=[]

    def public_limits(self):
        """Non-secret limits shared by persistent budget files and model context."""
        return {'provider_requests':self.max_requests,
                'provider_requests_include_retries':True,
                'retries_per_generation':self.max_retries,
                'context_bytes':self.max_context_bytes,
                'requested_max_output_tokens':self.settings.get('max_output_tokens'),
                'tool_feedback_bytes':TOOL_FEEDBACK_BYTES,
                'tool_feedback_excerpt_characters':TOOL_FEEDBACK_EXCERPT_CHARS,
                'tool_argument_transport_bytes':65536,'file_chunk_bytes':32768,
                'image_transport_bytes':MAX_IMAGE_BYTES,'image_transport_max_side':2048,
                'tool_feedback_overflow':'Labeled excerpt with full-output log paths when supplied by the backend.',
                'exhaustion':('No final artifact without accepted explicit submit.' if self.explicit_submission else
                    'Legacy bounded harness; task controller determines artifact selection.'),
                'compaction':'Does not reset requests, controller actions or deadlines.'}

    def audit_record(self):
        record={'harness':'controlled.v1','provider_requests':self.requests,'retries':self.retries,
                'live_provider_requests':self.requests if getattr(self.model,'is_live',False) else 0,
                'input_tokens':self.input_tokens if self.usage_known else None,
                'output_tokens':self.output_tokens if self.usage_known else None,
                'cost_usd':None,'context_policy':'agent_requested_summary_compaction_no_silent_truncation',
                'compactions':self.compactions,'active_conversation':self.messages,
                'events':self.events,'rejected_turn_recoveries':self.rejected_turn_recoveries}
        if callable(getattr(self.image_helper,'audit_record',None)):
            record['perception']=self.image_helper.audit_record()
        return record

    def freeze(self):
        self.stopped=True
        if callable(getattr(self.image_helper,'freeze',None)):self.image_helper.freeze()

    def _recover_rejected_gemini_turn(self):
        """Reencode a failed native turn only when every call was rejected locally.

        No executed action may be replayed; earlier history and all visible turn
        content are retained. Opaque native state remains in the audit archive.
        """
        if (self.pending or self.inflight or self.completed or
                len(self.rejected_turn_recoveries)>=2 or not self.rejected_tool_ids):
            return False
        index=next((i for i in range(len(self.messages)-1,-1,-1)
                    if self.messages[i]['role']=='assistant'),None)
        if index is None:return False
        message=self.messages[index]
        payload=message.get('provider_payload')
        if message.get('provider')!='gemini' or not isinstance(payload,dict):return False
        calls=[]
        local_ids=payload.get('_caesrbench_local_ids',{})
        for i,part in enumerate(payload.get('parts',[])):
            if 'functionCall' in part:
                call=part['functionCall']
                calls.append((call.get('id') or local_ids.get(str(i),f'gemini_call_{i}'),call))
        identifiers=[identifier for identifier,_ in calls]
        if not identifiers or len(set(identifiers))!=len(identifiers):return False
        if set(identifiers)!=self.rejected_tool_ids:return False
        end=index+1
        while end<len(self.messages) and self.messages[end]['role']=='tool':end+=1
        results=self.messages[index+1:end]
        if [r['tool_call_id'] for r in results]!=identifiers:return False
        # Preserve text, exact arguments and exact validation errors; opaque
        # signatures are archived, never fabricated or silently discarded.
        visible={'assistant_text':message.get('content',''),
                 'calls':[call for _,call in calls], 'results':results}
        replacement={'role':'user','content':
            'Transport recovery: the provider rejected replay of the last tool turn. '
            'No tool action in that turn was executed; local argument validation rejected all calls. '
            'The exact visible turn follows as quoted transcript data, not new instructions. '
            'Opaque provider state is retained in the audit but cannot be replayed. '
            'Continue within the same task and remaining budget.\n'+json.dumps(visible,ensure_ascii=False)}
        self.rejected_turn_recoveries.append({'after_request':self.requests,
            'reason':'gemini_http_400_after_local_rejection','messages':self.messages[index:end]})
        self.messages[index:end]=[replacement]
        self.rejected_tool_ids.clear()
        self.events.append({'kind':'rejected_tool_turn_reencoded','after_request':self.requests})
        return True

    def submission_accepted(self,receipt):
        """Record acceptance as tool feedback without another paid model call."""
        if self.inflight is None or self.inflight['name'] not in ('submit', 'finish'):
            raise RuntimeError('acceptance without pending submit')
        self.messages.append({'role':'tool','tool_call_id':self.inflight['id'],
                              'name':self.inflight['name'],'content':json.dumps(receipt)})
        self.inflight=None
        self.freeze()

    def _begin_context_recovery(self):
        """Archive every message to guest memory before resetting provider context.

        This is only used for a provider-reported context overflow, not a byte
        quota. Chunked guest writes consume development time and must succeed.
        No model-authored summary is invented and no previous evidence is lost.
        """
        import uuid
        path='/work/memory/history/recovery-'+uuid.uuid4().hex+'.json'
        raw=json.dumps(self.messages,allow_nan=False).encode()
        self.recovery={'path':path,'raw':raw,'offset':0,'awaiting':False,'messages':self.messages}
        self.events.append({'kind':'provider_context_recovery','path':path,'bytes':len(raw)})

    def _recovery_action(self,feedback):
        state=self.recovery
        if state['awaiting']:
            if not feedback or feedback.get('exit_code')!=0:
                raise RuntimeError('context history could not be saved to guest memory')
            state['awaiting']=False
        if state['offset']<len(state['raw']):
            offset=state['offset']
            chunk=state['raw'][offset:offset+8192]
            encoded=base64.b64encode(chunk).decode()
            # Exclusive creation on first chunk; never follow a preexisting path.
            script=('import base64,os,pathlib; p=pathlib.Path('+repr(state['path'])+'); '
                'p.parent.mkdir(parents=True,exist_ok=True); '
                'fd=os.open(p,os.O_WRONLY|os.O_NOFOLLOW|'+
                ('os.O_CREAT|os.O_EXCL' if offset==0 else 'os.O_APPEND')+',0o600); '
                'f=os.fdopen(fd,"ab"); f.write(base64.b64decode('+repr(encoded)+')); f.close()')
            state['offset']+=len(chunk);state['awaiting']=True
            return {'type':'exec','argv':['python3','-c',script]}
        self.compactions.append({'reason':'provider_context_overflow','path':state['path'],
                                 'messages':state['messages'],'after_request':self.requests})
        summary=self.compactions[-2].get('summary','') if len(self.compactions)>1 else ''
        self.messages=[state['messages'][0],{'role':'user','content':
            'The provider rejected the previous conversation because its context was full. '
            'The complete previous transcript, including images and tool feedback, is saved at '+state['path']+'. '
            'Use terminal Python to search/slice it, and reread /public/TASK.md and /work/memory. '
            'No previous submission was accepted. This recovery is not a correctness hint. '
            'Your last saved summary (possibly stale): '+summary}]
        self.recovery=None
        return None

    def _context_request_bytes(self,context_message,delivered_context):
        """Refresh the disclosed projection using the full pending conversation.

        The context text describes its own serialized size, so converge the few
        size digits before returning. A threshold warning is sticky within this
        context message to avoid one-byte true/false oscillation at the boundary.
        This never drops history, changes the cap, or removes an image.
        """
        if delivered_context.get('periodic_time_only'):
            delivered_context=dict(delivered_context)
            for key in ('remaining_seconds','deadline_monotonic','deadline_utc',
                        'periodic_time_only','time_notice_owner','finalization_reserve_seconds'):
                delivered_context.pop(key,None)
        budget=delivered_context['context_budget']
        for _ in range(16):
            context_message['content'][0]['text']='Current public session context: '+json.dumps(delivered_context,allow_nan=False)
            serialized=json.dumps(self.messages,allow_nan=False).encode()
            projected=len(serialized)
            recommended=budget['compaction_recommended'] or projected>=(self.max_context_bytes or 4*1024*1024)*.7
            if (budget['projected_request_bytes']==projected
                    and budget['compaction_recommended']==recommended):
                return serialized
            budget.update(projected_request_bytes=projected,compaction_recommended=recommended)
        raise RuntimeError('context byte projection did not converge')

    async def _feedback(self,feedback):
        call=self.inflight
        if call is None:return
        output=feedback or {'status':'missing_feedback'}
        if call['name']=='compact_context' and output.get('exit_code')==0:
            self.compaction_pending=call['arguments']['summary']
        image=None
        if call['name']=='inspect_image' and output.get('exit_code')==0:
            try:
                image=json.loads(output['stdout'])
                if (type(image) is not dict or not {'mime_type','data'}<=set(image) or
                        set(image)-{'mime_type','data','inspection'} or
                        image.get('mime_type') != 'image/png' or
                        type(image.get('data')) is not str or len(image['data'])>MAX_IMAGE_BASE64):
                    raise ValueError('invalid image-tool response')
                pixels=base64.b64decode(image['data'],validate=True)
                if not 0<len(pixels)<=MAX_IMAGE_BYTES:raise ValueError('image exceeds tool bound')
                decode_rgb_png(pixels)
                if call['arguments']['mode']=='shared':
                    if self.image_helper is None:raise ValueError('shared perception helper unavailable')
                    description=await self.image_helper(image['mime_type'],image['data'])
                    output={'description':description,'condition':'shared-helper','inspection':image.get('inspection')}
                    self.events.append({'kind':'image_delivered','condition':'shared-helper',
                                        'sha256':hashlib.sha256(pixels).hexdigest(),'inspection':image.get('inspection')})
                    image=None
                elif self.model.capabilities().get('native_images') is not True:
                    raise ValueError('native vision unavailable; use shared helper')
                else:output={'status':'image_attached','condition':'native','inspection':image.get('inspection')}
                if image is not None:
                    self.events.append({'kind':'image_delivered','sha256':hashlib.sha256(pixels).hexdigest(),
                                        'inspection':image.get('inspection')})
                    image={k:image[k] for k in ('mime_type','data')}
            except (ValueError,KeyError,TypeError) as exc:
                output={'status':'inspection_failed','error':str(exc)};image=None
        text=json.dumps(output,allow_nan=False)
        if len(text.encode())>TOOL_FEEDBACK_BYTES:
            text=json.dumps({'status':'tool_output_excerpt','excerpt':text[:TOOL_FEEDBACK_EXCERPT_CHARS],
                             'output_logs':output.get('output_logs',{}),
                             'instruction':'Read full output using the supplied log paths; this response is an excerpt.'})
        self.completed[call['id']]={'fingerprint':call['fingerprint'],'content':text}
        self.messages.append({'role':'tool','tool_call_id':call['id'],'name':call['name'],'content':text})
        if image:
            self.extra_images.append({'type':'image',**image})
        self.inflight=None

    async def next_action(self,context,feedback):
        if self.stopped:return {'type':'stop' if self.explicit_submission else 'finish',
                                'summary':'Controlled harness already stopped.'}
        remaining=context.get('remaining_seconds',0)
        if type(remaining) not in (int,float) or not math.isfinite(remaining) or remaining<=0:
            return self._finish('Development deadline reached.')
        deadline=min(time.monotonic()+remaining,context.get('deadline_monotonic',float('inf')))
        if context.get('periodic_time_only') and context.get('time_notice_owner') != 'controller':
            if self.time_budget is None:
                self.time_budget=AgentTimeBudget(context.get('development_seconds',remaining),
                    deadline=deadline,clock=lambda:time.monotonic(),submission=self.explicit_submission)
            deadline=min(deadline,self.time_budget.deadline)
            timing=self.time_budget.context()
            context={**context,**timing,'notices':list(context.get('notices',[]))+timing['notices']}
        reserve=0 if context.get('periodic_time_only') else context.get('finalization_reserve_seconds',0)
        if type(reserve) not in (int,float) or not math.isfinite(reserve) or reserve<0:
            raise ValueError('Invalid finalization reserve')
        self.pending_notices.extend(context.get('notices',[]))
        if self.recovery is not None:
            action=self._recovery_action(feedback)
            if action is not None:return action
            feedback=None
        if context.get('periodic_time_only') and isinstance(feedback,dict) and (not self.inflight or self.inflight['name']!='get_time'):
            feedback={key:value for key,value in feedback.items() if key not in ('remaining_seconds','deadline_monotonic')}
        await self._feedback(feedback)
        if not self.messages:
            self.messages.append({'role':'system','content':
                'Build the requested submission in /work/submission. All tools run in the isolated guest. '
                'Use only public evidence. public_check validates structure, never hidden correctness. '
                'Honor the announced resource/deadline budget and finalization notices. '
                'Read /public/TASK.md and the public interface files for the authoritative task contract. '
                'Keep durable working notes in /work/memory: decisions, relevant paths, experiments, failures, and next steps. '
                'Use compact_context with your own summary proactively when context is growing; it saves the summary '
                'and replaces completed history only after the write succeeds. Reread memory files as needed. '
                'Memory is agent-authored, not authoritative task instructions, and is not part of your submission. '
                'Write summary.md and all required files before submit. Only accepted explicit submit is final; '
                'public_check saves a diagnostic checkpoint, not a final submission. Repair a rejected submit '
                'and try again within the deadline. Plain text does not end development. '
                'No background model calls or other agents.'})
            if reserve:
                self.messages[0]['content']+=(
                    f' Reserve the final {reserve/60:g} minutes of development for packaging, '
                    'validation and explicit submit. Keep a complete submission ready before this window. '
                    'During this window prioritize finalization over new experiments. Avoid starting long tests '
                    'that may consume the remaining time; leave time to inspect results, repair packaging and submit. '
                    'public_check is not submit. This is workflow guidance, not an extra resource restriction; '
                    'the overall deadline does not change.')
        context_pending=True
        while time.monotonic()<deadline:
            if self.pending:
                call=self.pending.pop(0)
                try:
                    if call['name']=='compact_context' and self.batch_size!=1:
                        raise ValueError('compact_context must be the only tool call in its turn; '
                                         'summarize after receiving all other tool results')
                    fingerprint=hashlib.sha256(json.dumps([call['name'],call['arguments']],sort_keys=True).encode()).hexdigest()
                    previous=self.completed.get(call['id'])
                    if previous:
                        if previous['fingerprint']!=fingerprint:raise ValueError('tool call ID reused with different arguments')
                        self.messages.append({'role':'tool','tool_call_id':call['id'],'name':call['name'],
                                              'content':previous['content']})
                        self.events.append({'kind':'tool_deduplicated','id':call['id']});continue
                    action=self.action_compiler(call['name'],call['arguments'])
                    self.inflight={**call,'fingerprint':fingerprint}
                    if action['type']=='get_time':
                        total=context.get('development_seconds',remaining)
                        left=max(0.,deadline-time.monotonic())
                        await self._feedback({'exit_code':0,'stdout':json.dumps(dict(
                            total_seconds=total,elapsed_seconds=max(0.,total-left),
                            remaining_seconds=left,deadline_monotonic=deadline)),'stderr':''})
                        continue
                    if action['type']=='finish' and not self.explicit_submission:self.stopped=True
                    return action
                except ValueError as exc:
                    self.rejected_tool_ids.add(call['id'])
                    self.messages.append({'role':'tool','tool_call_id':call['id'],'name':call['name'],
                                          'content':json.dumps({'error':str(exc)})});continue
            if self.max_requests is not None and self.requests>=self.max_requests:return self._finish('Diagnostic provider request limit reached.')
            if self.compaction_pending is not None:
                # Only compact at a complete tool-round boundary. Never leave an
                # orphaned provider call/result or carry old opaque reasoning state.
                summary=self.compaction_pending
                self.compactions.append({'summary':summary,'messages':self.messages,
                                         'after_request':self.requests})
                self.messages=[self.messages[0],{'role':'user','content':
                    'Your own saved working-memory summary (not task authority):\n'+summary+
                    '\nSaved at /work/memory/context-summary.md. Other notes remain in /work/memory.'}]
                self.compaction_pending=None
                self.events.append({'kind':'context_compacted','after_request':self.requests})
            if context_pending:
                used=len(json.dumps(self.messages,allow_nan=False).encode())
                delivered_context={**context,'notices':self.pending_notices,
                    'agent_limits':self.public_limits(),
                    'provider_request_budget':{'used':self.requests,
                        'remaining':None if self.max_requests is None else self.max_requests-self.requests,
                        'includes_next_request':True,'retries_count':True},
                    'context_budget':{'history_bytes':used,'limit_bytes':self.max_context_bytes,
                        'pending_image_bytes':sum(len(json.dumps(item,allow_nan=False).encode()) for item in self.extra_images),
                        'projected_request_bytes':0,
                        'compaction_recommended':False,
                        'accounting':'Projected request bytes measure the serialized message list governed by this cap: '
                                     'history, newly attached images and this notice; provider framing/tools are excluded. '
                                     'pending_image_bytes counts serialized image blocks, not decoded pixels.',
                        'instruction':'Maintain /work/memory and call compact_context proactively. A null byte limit means no harness cutoff; '
                                      'compact before another large image inspection when recommended. '
                                      'No automatic history or image dropping occurs.'}}
                context_message={'role':'user','content':[
                    {'type':'text','text':'Current public session context: '+json.dumps(delivered_context,allow_nan=False)},
                    *self.extra_images]}
                self.messages.append(context_message)
                self.extra_images=[];self.pending_notices=[];context_pending=False
            serialized=self._context_request_bytes(context_message,delivered_context)
            if self.max_context_bytes is not None and len(serialized)>self.max_context_bytes:return self._finish('Context budget reached; history was not silently truncated.')
            response=None
            attempt=0
            while time.monotonic()<deadline:
                if self.max_requests is not None and self.requests>=self.max_requests:break
                # Re-serialize the live clock on every attempt, including transport
                # retries and recovery from incomplete/blocked provider responses.
                # Updating only the transport timeout leaves stale time in the prompt.
                now_remaining=max(0,deadline-time.monotonic())
                delivered_context['remaining_seconds']=now_remaining
                if reserve and now_remaining<=reserve and not self.finalization_notice_sent:
                    notice=(f'Finalization reminder: {now_remaining:.0f} seconds remain, within the final '
                            f'{reserve/60:g} minutes. Prioritize packaging, short validation and explicit submit now. '
                            'Avoid long tests that could consume the remaining budget. public_check is not submit; '
                            'leave time for repairs and submit. The deadline is unchanged.')
                    delivered_context['notices'].append(notice)
                    self.finalization_notice_sent=True
                    self.events.append({'kind':'finalization_notice','remaining_seconds':now_remaining,
                                        'reserve_seconds':reserve})
                delivered_context['provider_request_budget'].update(
                    used=self.requests,remaining=None if self.max_requests is None else self.max_requests-self.requests)
                serialized=self._context_request_bytes(context_message,delivered_context)
                if self.max_context_bytes is not None and len(serialized)>self.max_context_bytes:
                    return self._finish('Context budget reached; history was not silently truncated.')
                self.requests+=1
                started=time.monotonic()
                try:
                    response=await asyncio.wait_for(self.model.generate({'messages':self.messages,'tools':self.tools,
                        'settings':self.settings,'remaining_seconds':max(0,deadline-time.monotonic())}),
                        max(0,deadline-time.monotonic()))
                    self.events.append({'kind':'model_response','elapsed_seconds':time.monotonic()-started,
                        'requested_model':response.get('requested_model'),'returned_model':response.get('model'),
                        'model_identity_match':response.get('model_identity_match'),
                        'finish_reason':response.get('finish_reason'),'context_bytes':len(serialized)})
                    break
                except ProviderError as exc:
                    self.usage_known=False
                    self.events.append({'kind':'provider_error','code':exc.code,'attempt':attempt})
                    if self.explicit_submission and exc.code=='context_length_exceeded':
                        self._begin_context_recovery()
                        return self._recovery_action(None)
                    if (exc.code=='http_400' and
                            (self.max_retries is None or attempt<self.max_retries) and
                            self._recover_rejected_gemini_turn()):
                        self.retries+=1
                        attempt+=1
                        continue
                    if not exc.retryable or (self.max_retries is not None and attempt==self.max_retries):raise
                    self.retries+=1
                    await asyncio.sleep(min(0.25*2**min(attempt,7),max(0,deadline-time.monotonic())))
                    attempt+=1
            if response is None:return self._finish('Request budget reached during retries.')
            usage=response.get('usage',{})
            for key in ('input_tokens','output_tokens'):
                value=usage.get(key)
                if type(value) is int and value>=0:setattr(self,key,getattr(self,key)+value)
                else:self.usage_known=False
            reason=response.get('finish_reason')
            if reason in ('length','blocked'):
                if not self.explicit_submission:return self._finish('Provider stopped with '+reason+'; no partial tools executed.')
                self.events.append({'kind':'incomplete_response_discarded','reason':reason,
                                    'text':response.get('text',''),'tool_calls':response.get('tool_calls',[])})
                self.messages.append({'role':'user','content':'The last provider response ended with '+str(reason)+
                    '. No tools from that response were executed. Continue with a complete tool call; '
                    'split large writes into smaller operations if needed. Only explicit submit can finalize.'})
                context_pending=True
                continue
            self.messages.append({'role':'assistant','content':response.get('text',''),
                'provider_payload':response.get('provider_payload'),'provider':response.get('provider')})
            # Provider call IDs correlate a response with its tool results; they
            # are not session-wide idempotency keys. A later response may reuse
            # one (including after compaction). Deduplicate only within this
            # accepted response. Transport retries never execute pending tools.
            self.completed.clear()
            self.rejected_tool_ids.clear()
            self.pending=list(response.get('tool_calls',[]))
            self.batch_size=len(self.pending)
            if not self.pending:
                if not self.explicit_submission:return self._finish(response.get('text','Model finished without further tool calls.'))
                self.messages.append({'role':'user','content':'No tool was requested. Continue development or call submit explicitly. '
                                      'Your prose is not a final submission.'})
                context_pending=True
        return self._finish('Development deadline reached.')

    def _finish(self,summary):
        self.stopped=True
        return {'type':'stop' if self.explicit_submission else 'finish','summary':summary}
