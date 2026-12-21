"""Two-camera preactivation checks, supervised by the shared startup controller."""
import copy
from caesrbench.tasks.c3_common.startup_contract import StartupError, write_report
from caesrbench.tasks.c3_common.startup_checks import fingerprint, validate_observation, _finite, camera_specs


def worker_receipts(world):
    bridge=world._render.bridge
    workers=getattr(bridge,'workers',{'all':bridge})
    return {name:{**worker.last_startup_receipt,'pid':worker.process.pid} for name,worker in workers.items()}


def check_world(world,spec,journal):
    cameras=camera_specs(world,spec)
    journal.begin('scene');_finite(world,spec)
    before=fingerprint(world)
    journal.finish(state_sha256=before,representative_case='initial',cameras=cameras)
    rendered=world.renderer_kind is not None
    if rendered:
        journal.begin('first_render')
        world.start_renderer();world._frame_tick=None;world._refresh_images()
        first=validate_observation(world.observe(),cameras)
        receipts=worker_receipts(world)
        journal.finish(frame_sha256=first,render_receipt=receipts)
        journal.begin('subsequent_render')
        pose=copy.copy(world.data)
        # Already forwarded, detached camera transforms; never mutate live state.
        pose.cam_xpos[:,0]+=.25
        frames=world._render(pose)
        changed=validate_observation({'cameras':{k:dict(rgb=v) for k,v in frames.items()}},cameras)
        next_receipts=worker_receipts(world)
        for name,old in receipts.items():
            current=next_receipts[name]
            if current['pid']!=old['pid'] or current['request_id']==old['request_id']:
                raise StartupError('Missing independent render completion in same worker',category='interface')
        if any(first[k]==changed[k] for k in first):
            raise StartupError('Camera perturbation did not reach both images',category='interface')
        journal.finish(frame_sha256=changed,render_receipt=next_receipts,detached_pose_change='camera X +0.25m')
    else:
        journal.report['render_checks']='not_applicable'
    journal.begin('initial_observation')
    world._frame_tick=None;world._refresh_images()
    observation=world.observe()
    restored=validate_observation(observation,cameras,rendered=rendered)
    if rendered:
        final=worker_receipts(world)
        if restored!=first:raise StartupError('Restored initial images differ from initial scene',category='interface')
        if any(final[n]['request_id']==next_receipts[n]['request_id'] for n in receipts):
            raise StartupError('Initial observation reused a stale render receipt',category='interface')
        if any(final[n]['pid']!=receipts[n]['pid'] for n in receipts):
            raise StartupError('Renderer restarted before activation')
    after=fingerprint(world)
    if before!=after:raise StartupError('Startup changed physical state, history or RNG')
    journal.finish(state_before=before,state_after=after,formal_initial_observation=True,frame_sha256=restored,
                   render_receipt=final if rendered else None)
    journal.report.update(status='passed',cameras=cameras,rendered=rendered)
    write_report(journal.path,journal.report)
    return observation
