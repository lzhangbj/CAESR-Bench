"""Trusted adapters for D7's wrapped renderers; never step the online world."""
import copy

from .startup_contract import StartupError, write_report
from .startup_checks import camera_specs, fingerprint, validate_observation, _finite


def bridge(world, task_id):
    return world._renderer.renderer if task_id == 'D7.1' else world._renderer.bridge


def invalidate_images(world, task_id):
    if task_id == 'D7.2':
        world._session._rgb = None
    elif task_id == 'D7.1':
        world._frames = {}
        world._rendered_tick = None
    else:
        world._frames = {}
        world._rendered_frame_tick = None


def receipt(renderer):
    value = copy.deepcopy(getattr(renderer, 'last_startup_receipt', None))
    if not value or not value.get('request_id'):
        raise StartupError('Missing renderer completion receipt', category='interface')
    return dict(value, pid=renderer.process.pid)


def require_new(previous, current):
    if previous['pid'] != current['pid'] or previous['request_id'] == current['request_id']:
        raise StartupError('Renderer restarted or returned cached completion', category='interface')


def check_world(world, spec, journal):
    cameras = camera_specs(world, spec)
    journal.begin('scene')
    _finite(world, spec)
    before = fingerprint(world)
    journal.finish(state_sha256=before, cameras=cameras, representative_case='initial',
                   formal_profile=spec.profile)
    rendered = world.renderer_kind is not None
    if rendered:
        journal.begin('first_render')
        world.start_renderer()
        invalidate_images(world, spec.task_id)
        first_observation = world.observe()
        first = validate_observation(first_observation, cameras)
        renderer = bridge(world, spec.task_id)
        first_receipt = receipt(renderer)
        journal.finish(frame_sha256=first, render_receipt=first_receipt)
        journal.begin('subsequent_render')
        pose = copy.copy(world.data)
        pose.cam_xpos[:, 0] += .25
        renderer.sync(pose)
        frames = {name: dict(rgb=rgb, depth_m=depth)
                  for name, (rgb, depth) in renderer.render([c[0] for c in cameras]).items()}
        changed = validate_observation({'cameras': frames}, cameras)
        second_receipt = receipt(renderer)
        require_new(first_receipt, second_receipt)
        if any(first[name] == changed[name] for name in first):
            raise StartupError('Detached pose change did not reach every camera', category='interface')
        journal.finish(frame_sha256=changed, render_receipt=second_receipt,
                       detached_pose_change='camera X +0.25m')
    else:
        journal.report['render_checks'] = 'not_applicable'
    journal.begin('initial_observation')
    invalidate_images(world, spec.task_id)
    observation = world.observe()
    restored = validate_observation(observation, cameras, rendered=rendered)
    if rendered:
        final_receipt = receipt(bridge(world, spec.task_id))
        require_new(second_receipt, final_receipt)
        if restored != first:
            raise StartupError('Formal initial frames differ from initial scene', category='interface')
        for name, *_ in cameras:
            frame = observation['cameras'][name]
            if frame['tick'] != 0 or frame['time_s'] != 0:
                raise StartupError('Initial camera sampling time changed', category='interface')
    after = fingerprint(world)
    if before != after:
        raise StartupError('Startup changed physical state, RNG or task history')
    journal.finish(state_before=before, state_after=after, formal_initial_observation=True,
                   frame_sha256=restored, render_receipt=final_receipt if rendered else None)
    journal.report.update(status='passed', cameras=cameras, rendered=rendered)
    write_report(journal.path, journal.report)
    return observation
