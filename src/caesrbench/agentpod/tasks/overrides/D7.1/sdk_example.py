"""Observe-only smoke script for D7.1 (online). Run inside the agent sandbox with /public on PYTHONPATH."""
import json
from c3_client import Client, observation_from

client = Client()
obs = observation_from(client.observe())
print("tick", obs["tick"], "time_s", obs["time_s"])
for name in ['left_position', 'left_velocity', 'left_effort', 'left_wrist_wrench', 'left_fingertip_load', 'right_position', 'right_velocity', 'right_effort', 'right_wrist_wrench', 'right_fingertip_load']:
    print(name, obs[name])
for cam in ['side', 'right_wrist']:
    rgb = obs["cameras"][cam]["rgb"]
    print(cam, rgb.shape, "RGB only", "frame tick", obs["cameras"][cam]["tick"])
print("time", json.dumps(client.get_time()))
# A locally validated example action (not sent):
print(client.action(**{'left_arm': [0.0, 0.0, 0.0, -1.5708, 0.0, 1.8675, 0.0], 'left_hand': [0.0, 0.707, 0.7675, 0.6955, 0.0, 0.707, 0.7675, 0.6955, 0.0, 0.707, 0.7675, 0.6955, 0.8295, 0.529, 0.7275, 0.7785], 'right_arm': [0.0, 0.0, 0.0, -1.5708, 0.0, 1.8675, 0.0], 'right_hand': [0.0, 0.707, 0.7675, 0.6955, 0.0, 0.707, 0.7675, 0.6955, 0.0, 0.707, 0.7675, 0.6955, 0.8295, 0.529, 0.7275, 0.7785]}))
# Sending actions: client.step(action) or client.execute([a1, a2, ...]) (1-100 per batch).
# D7: the episode is irrevocable; client.finish() ends it and returns the terminal result.
