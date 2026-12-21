"""Typed effective contract composed from the existing authorities.

InterfaceSpec owns action/sensor geometry. Task modules own physical rules and
limits; this projection reads their *effective* values after configure(), never
starts a world, and never exports hidden case data or D7.2's private reference.
"""
from dataclasses import asdict, dataclass, fields
import hashlib
import json
from caesrbench.runtime.c2_c3_instructions import optimization_guidance
from .scoring_disclosure import OBJECTIVE

PROTOCOL_VERSION = 'c3-runtime-v5'


@dataclass(frozen=True)
class EffectiveContract:
    task_id: str
    profile: str
    mode: str
    content_version: str
    protocol_version: str
    control_dt_s: float
    physics_dt_s: float
    batch_max_actions: int
    active_stage_seconds: int
    final_max_actions: int | None
    final_evaluation_seconds: int | None
    automatic_success_end: bool
    artifact_kind: str | None
    allow_reset: bool
    feedback_defaults: dict
    scoring: dict
    submission_limits: dict
    budget: dict

    def public(self):
        return asdict(self)

    @property
    def digest(self):
        encoded = json.dumps(self.public(), sort_keys=True, separators=(',', ':'), allow_nan=False)
        return hashlib.sha256(encoded.encode()).hexdigest()


@dataclass(frozen=True)
class ExplicitContractContext:
    """An explicit immutable contract supplied by a trusted versioned launcher.

    This class performs no task imports. The caller authenticates the source and
    the permitted migration delta; no global task constants are changed.
    """
    _json: str

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict) or set(value) != {f.name for f in fields(EffectiveContract)}:
            raise ValueError('Explicit effective contract has unexpected fields')
        return cls(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False))

    def resolve(self, profile):
        value = json.loads(self._json)
        if value.get('profile') != profile:
            raise ValueError('Explicit effective contract profile mismatch')
        return EffectiveContract(**value)


def resolve(profile, *, context=None):
    if context is not None:
        if not isinstance(context, ExplicitContractContext):
            raise TypeError('Expected ExplicitContractContext')
        return context.resolve(profile)
    from . import wave1_profiles as profiles
    from .d9_feedback import FeedbackConfig
    from .online_feedback import FeedbackConfig as OnlineFeedbackConfig
    from .submission_limits import for_task
    module = profiles.task_module(profile)
    mode = profiles.mode(profile)
    spec = module.SPEC
    budget = profiles.budget_metadata(profile)
    scoring = dict(module.public_spec()['scoring'])
    if spec.task_id == 'D7.2':
        scoring.pop('reference_ticks', None)
    return EffectiveContract(
        task_id=spec.task_id, profile=profile, mode=mode,
        content_version=getattr(module, 'CONTENT_VERSION', 'legacy'),
        protocol_version=PROTOCOL_VERSION,
        control_dt_s=spec.control_dt_s, physics_dt_s=spec.physics_dt_s,
        batch_max_actions=spec.batch_max_actions,
        active_stage_seconds=getattr(module, 'ACTIVE_STAGE_SECONDS', profiles.ACTIVE_SECONDS),
        final_max_actions=(None if mode == 'online' else
            getattr(module, 'FINAL_MAX_TICKS', profiles.D8_REPLAY_MAX_TICKS) if mode == 'offline' else
            getattr(module, 'POLICY_CASE_TICKS', profiles.POLICY_CASE_TICKS)),
        final_evaluation_seconds=budget['final_evaluation_seconds'],
        automatic_success_end=profiles.automatic_online_end(profile),
        artifact_kind={'online':None, 'offline':'action_sequence', 'policy':'policy_program'}[mode],
        allow_reset=mode != 'online',
        feedback_defaults=(OnlineFeedbackConfig() if mode == 'online' else FeedbackConfig()).to_dict(),
        scoring=scoring, submission_limits=for_task(spec.task_id).public(), budget=budget)


def instructions(profile, *, context=None):
    c = resolve(profile) if context is None else resolve(profile, context=context)
    end = ('Success automatically ends the live episode; finish is optional early stopping, and no artifact is submitted.'
           if c.automatic_success_end else
           'Success does not automatically submit. Explicitly submit a validated artifact before the original deadline.')
    return (optimization_guidance(c.mode) + '\n\n' + OBJECTIVE + '\n\n' +
            f'Generated current contract ({c.protocol_version}): control period {c.control_dt_s:g} s; '
            f'at most {c.batch_max_actions} actions per batch. Default active wall budget {c.active_stage_seconds} s; '
            'the run budget.json and initial time notice define any explicit run override. '
            f'{end} Reset is {"available in development" if c.allow_reset else "forbidden"}. '
            f'Final action cap: {c.final_max_actions if c.final_max_actions is not None else "none"}; '
            'The action cap is a hard execution limit. '
            'Null quota values are qualified by null_semantics: not_applicable or unbounded; never unspecified. '
            'Read feedback.json for this run; task_success is a switch and success is the response field. '
            'Numerical scores, checkpoint weights and scoring parameters are never exposed on the public runtime channel. '
            f'Artifact limits: {json.dumps(c.submission_limits, sort_keys=True)}. '
            'SDK/service contract mismatches are rejected before actions. Raw legacy transport requests without '
            'identity are retained for trusted integrations; legacy task_success response consumers must migrate to success.')
