"""D9 task consumer of C3 recording modes; never a Pod or policy-process launcher."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import tempfile

from caesrbench.harbor.adapters import ValidationResult
from caesrbench.harbor.artifact_data import ConfigFile, DataInput, StageDataPlan
from caesrbench.harbor.c3_contract import C3ContractContext
from caesrbench.harbor.c3_modes import (freeze_submission, read_native_reports,
    release_frozen_development, run_original_policy_case, run_policy_cases)
from caesrbench.harbor.c3_session import C3SessionRequest
from caesrbench.harbor.lifecycle import _walk
from caesrbench.harbor.registry import load_profiles
from caesrbench.harbor.schema import ContractError, FileIdentity
from caesrbench.harbor.tasks.d9 import D9Preparation, TASK_IDS, audit_profile
from caesrbench.tasks.c3_common.policy_runner import validate_manifest
from caesrbench.tasks.c3_common.wave1_lifecycle import freeze_tree, verify_frozen_tree


class D9PolicyAdapter:
    """Bound task logic. All allocation, clocks, acceptance and cleanup are shared.

    A channel factory is a trusted recording fixture, receives the explicit native
    context and accepted command, and supplies call/mailbox. No candidate is run
    here. Production deployment requires a separately qualified shared transport.
    """
    def __init__(self, binding, package_root, context, source_inventory):
        self.binding = binding
        self.root = Path(package_root).resolve()
        self.profile = load_profiles(revision='round7')[binding.task_id]
        self.context = context
        if binding.task_id not in TASK_IDS or not isinstance(context, C3ContractContext):
            raise ContractError('Explicit D9 binding and C3 context required')
        audit_profile(self.profile)
        self.decoder = D9Preparation(self.root, source_inventory)
        self.source_item = source_inventory['tasks'][binding.task_id]
        if binding.case_ids != tuple(self.source_item['final_cases']):
            raise ContractError('D9 original ordered cases differ from binding')
        self.verify()

    def verify(self):
        from caesrbench.harbor.verification import published_result
        return published_result('d9.package-static-v1',
            [str(self.root), self.binding.sha256, self.profile.sha256, self.context.sha256],
            self._verify_static)

    def _verify_static(self):
        self.binding.verify(self.root, self.profile)
        self.binding.validate_identity(self.profile)
        self.context.verify(profile=self.profile, binding=self.binding, public_root=self.root/'public')
        context_file = self.root/'metadata/c3_context.json'
        if C3ContractContext.from_dict(json.loads(context_file.read_text())).sha256 != self.context.sha256:
            raise ContractError('Installed and supplied D9 contexts differ')

    def _inputs(self, role, case, accepted=None):
        inputs = []
        for name in self.binding.stage_inputs[role]:
            # D9.1 has discrete scene/initial files. Other tasks encode cases in
            # task code/fixture arrays, retained only on the trusted simulator.
            if '/assets/cases/' in name:
                member = name.split('/assets/cases/', 1)[1].split('/', 1)[0]
                allowed = self.binding.case_ids[:3] if role == 'development_simulator' else (case,)
                if member in self.binding.case_ids and member not in allowed:
                    continue
            guest = ('/'+name if name.startswith('public/') else
                     '/workspace/session/c3-private/'+name)
            inputs.append(DataInput('static_'+str(len(inputs)), 'static', name, guest))
        configs = ()
        if role in ('development_simulator', 'final_simulator'):
            configs = (ConfigFile('/workspace/session/c3-config.json', {
                'profile': self.profile.data['profile'], 'case': case,
                'context': self.context.data['effective_contract'], 'mode': 'development' if role.startswith('development') else 'policy',
                'public_root': '/public', 'private_root': '/workspace/session/c3-private',
            }),)
        if role == 'policy':
            receipt = accepted.verify()
            inputs.extend(DataInput('candidate_'+str(i), 'accepted', row['path'], '/submission/'+row['path'])
                          for i, row in enumerate(receipt['files']))
            manifest = validate_manifest(accepted.directory/'artifact', self.profile.data['profile'])
            configs = (ConfigFile('/workspace/policy-command.json', {
                'command': manifest['command'], 'public_root': '/public',
            }),)
        return StageDataPlan(tuple(inputs), configs, '/output')

    def development_request(self, controls, *, case='dev_1'):
        self.verify()
        request = C3SessionRequest(self.binding, self.profile, self.root, self.context,
            'development', case, controls, input_plans={role:self._inputs(role,case)
                for role in ('development','development_simulator')})
        request.verify()
        return request

    def validate_submission(self, path):
        """Original manifest and bounded-tree checks, with the new explicit identity."""
        try:
            validate_manifest(path, self.profile.data['profile'])
            with tempfile.TemporaryDirectory(prefix='d9-c3-validation-') as temporary:
                frozen = Path(temporary)/'frozen'
                receipt = freeze_tree(path, frozen, profile=self.profile.data['profile'], context=self.context.native)
                verify_frozen_tree(frozen, self.profile.data['profile'], require_identity=True, context=self.context.native)
                return ValidationResult(True, (), tuple(FileIdentity(row['path'], row['sha256']) for row in receipt['files']))
        except (ValueError, OSError, UnicodeError) as exc:
            return ValidationResult(False, (str(exc),), ())

    def freeze(self, session, source, destination, *, stop_writers):
        self.verify()
        if (session.request.binding.sha256 != self.binding.sha256 or
                session.request.context.sha256 != self.context.sha256):
            raise ContractError('D9 freeze session identity differs')
        from caesrbench.harbor.c3_modes import validate_candidate
        validate_candidate(session, self.validate_submission, source)
        limits = self.profile.data['limits']
        # Inventory is only an allowlist; shared freeze checks it again after
        # stop_writers and native freeze_tree checks original per-file/entry caps.
        names = tuple(_walk(Path(source), max_bytes=limits['submission_bytes'],
            max_entries=limits['max_entries'], protection=session.request.controls.transfer))
        def native_freezer(selected, target, *, context):
            validate_manifest(selected, self.profile.data['profile'])
            receipt = freeze_tree(selected,target,profile=self.profile.data['profile'],context=context)
            verify_frozen_tree(target,self.profile.data['profile'],require_identity=True,context=context)
            return receipt
        return freeze_submission(session,source=source,destination=destination,allowlist=names,
            validator=self.validate_submission,native_freezer=native_freezer,stop_writers=stop_writers,
            max_bytes=limits['submission_bytes'],max_entries=limits['max_entries'])

    async def release_development(self, session, frozen):
        return await release_frozen_development(session, frozen)

    def policy_requests(self, frozen, development, controls):
        self.verify()
        requests = tuple(C3SessionRequest(self.binding,self.profile,self.root,self.context,'policy',case,controls,
            input_plans={role:self._inputs(role,case,frozen.accepted) for role in ('policy','final_simulator')},
            accepted=frozen.accepted,development=development) for case in self.binding.case_ids)
        for request in requests:
            request.verify()
            frozen.verify(request)
            verify_frozen_tree(frozen.native_directory,self.profile.data['profile'],require_identity=True,context=self.context.native)
        return requests

    def policy_options(self, manifest):
        """Read original literal feature flags without importing a task World."""
        source = self.root/Path(self.source_item['entrypoints']['aggregate']).with_name('interface.py')
        flags = {'POLICY_TERMINAL_NOTIFICATION':False, 'FAULT_DISQUALIFIES_SUCCESS':False,
                 'POLICY_ALLOW_BATCHED_ACTIONS':False}
        for node in ast.parse(source.read_text()).body:
            if isinstance(node,ast.Assign):
                for target in node.targets:
                    if isinstance(target,ast.Name) and target.id in flags:
                        value = ast.literal_eval(node.value)
                        if type(value) is not bool:raise ContractError('Original policy feature flag must be bool')
                        flags[target.id] = value
        options = dict(terminal_notification=flags['POLICY_TERMINAL_NOTIFICATION'],
            fault_disqualifies_success=flags['FAULT_DISQUALIFIES_SUCCESS'],
            batch_max_actions=self.context.contract.batch_max_actions if flags['POLICY_ALLOW_BATCHED_ACTIONS'] else 1,
            feedback_config=self.context.contract.feedback_defaults)
        if self.binding.task_id == 'D9.2':
            from caesrbench.tasks.d9_2_load_passage.observation_options import validate_observation_options
            options['observation_options'] = validate_observation_options(manifest.get('observation',{}))
        return options

    def make_evaluator(self, frozen, channel_factory):
        """Construct one source-pinned case driver without allocating or freezing.

        C3Job owns the six-case loop. The same callable is used by evaluate.
        """
        self.verify()
        manifest = validate_manifest(frozen.accepted.directory/'artifact', self.profile.data['profile'])
        options = self.policy_options(manifest)
        async def evaluator(session, accepted):
            if (accepted != frozen or session.request.binding.sha256 != self.binding.sha256
                    or session.request.context.sha256 != self.context.sha256):
                raise ContractError('D9 single-case driver identity differs')
            frozen.verify(session.request)
            verify_frozen_tree(accepted.native_directory,self.profile.data['profile'],require_identity=True,context=self.context.native)
            call, mailbox = channel_factory(session, accepted, command=tuple(manifest['command']), context=self.context.native)
            # The shared wrapper may fail during configure/reset before entering
            # run_case's finally. Guarantee exactly-once mailbox close there too.
            class ClosingMailbox:
                closed = False
                def wait_ready(self, deadline):return mailbox.wait_ready(deadline)
                def request(self, payload, timeout):return mailbox.request(payload,timeout)
                def close(self):
                    if not self.closed:
                        self.closed = True
                        mailbox.close()
            guarded = ClosingMailbox()
            try:
                return run_original_policy_case(session,call=call,mailbox=guarded,options=options)
            finally:
                guarded.close()
        return evaluator

    async def evaluate(self, requests, frozen, *, channel_factory, admission, backend_factory, directory, **clocks):
        requests = tuple(requests)
        if not requests or any(r.binding.sha256!=self.binding.sha256 or r.context.sha256!=self.context.sha256 for r in requests):
            raise ContractError('D9 evaluator request identity differs')
        evaluator = self.make_evaluator(frozen, channel_factory)
        return await run_policy_cases(requests,frozen,evaluator,admission=admission,backend_factory=backend_factory,
                                      directory=directory,**clocks)

    def decode(self, requests, frozen, handoffs):
        """Verify shared receipts first, then reuse the original task score conversion."""
        self.verify()
        requests, handoffs = tuple(requests), tuple(handoffs)
        if len(handoffs)!=6 or tuple(r.case_id for r in requests)!=self.binding.case_ids:
            raise ContractError('D9 decoder requires the complete original ordered six cases')
        records=[]; uids=set(); workspaces=set(); sessions=set(); scopes=set()
        for request,handoff in zip(requests,handoffs):
            request.verify(); frozen.verify(request)
            receipt=handoff.verify();scopes.add((receipt['scope'],receipt['production_transport']))
            if (receipt.get('clock',{}).get('request_sha256')!=request.sha256 or
                    receipt['clock'].get('active_seconds')!=1200):
                raise ContractError('D9 handoff clock differs from the admitted request')
            expected=dict(task_id=self.binding.task_id,case_id=request.case_id,mode='policy',
                binding_sha256=self.binding.sha256,profile_sha256=self.profile.sha256,
                context_sha256=self.context.sha256,accepted_receipt_sha256=frozen.accepted.receipt_sha256)
            if any(receipt.get(k)!=v for k,v in expected.items()):
                raise ContractError('D9 handoff identity/order differs from its request')
            if receipt.get('mode_evidence',{}).get('native_freeze_sha256')!=frozen.native_receipt.sha256:
                raise ContractError('D9 handoff native freeze differs')
            resources=receipt['resources']
            new_uids={r['uid'] for r in resources}; new_workspaces={r['workspace_id'] for r in resources}
            if (len(resources)!=2 or len(new_uids)!=2 or len(new_workspaces)!=2 or
                    {r['role'] for r in resources}!={'policy','final_simulator'} or len({r['worker'] for r in resources})!=2 or
                    new_uids & uids or new_workspaces & workspaces or receipt['session_id'] in sessions):
                raise ContractError('D9 handoffs reuse a pair, worker or writable workspace')
            uids.update(new_uids);workspaces.update(new_workspaces);sessions.add(receipt['session_id'])
            record=read_native_reports(handoff)['case.json']
            if record.get('case')!=request.case_id or record.get('schema')!='c3-wave1-policy-case-v1':
                raise ContractError('D9 native case report identity differs')
            records.append(record)
        if len(scopes)!=1:raise ContractError('D9 cannot mix native and recording case handoffs')
        scope,native=scopes.pop()
        converted=self.decoder.decode_case_reports(self.binding.task_id,records,cleanup_confirmed=True)
        return dict(converted,scope=scope,primary_score=None,
            production_transport=native,scientific_result=False,
            handoff_sha256=[h.receipt_sha256 for h in handoffs])
