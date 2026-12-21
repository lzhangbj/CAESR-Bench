"""Protocol-only example: no actions, refreshes or finish calls are executed."""
from c3_client import Client, observation_from, rgbd
c = Client()
o = observation_from(c.observe())
print('target', o['feedback']['current_target'])
print('time', c.get_time())
for camera in ('head_rgb', 'left_wrist_rgb'):
    rgb, depth = rgbd(o, camera, c.spec)
    print(camera, rgb.shape, o['cameras'][camera]['sampled_proprioception'])
a = c.spec.action_dict(o['applied_target'])
# c.step(a) executes one action; c.execute([a1, a2]) returns only the last observation.
# c.refresh_ball() replaces only the ball, advances one tick and syncs the SDK tick.
# Three ordered full-ball crossings automatically end the episode.
# c.finish() is optional early stopping; no files or submit call are needed for success.
