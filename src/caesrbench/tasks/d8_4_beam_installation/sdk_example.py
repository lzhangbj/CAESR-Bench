"""Minimal protocol example; a legal action is not a guaranteed safe action."""
from c3_client import Client, observation_from
client=Client()
obs=observation_from(client.observe())
targets=obs['joint_targets']
action=client.action(slew_rad=[targets[0]],luff_rad=[targets[1]],hoist_length_m=obs['hoist_length_m'],hook_yaw_rad=[targets[2]],gate_m=[targets[3]])
reply=client.step(action)
print({k:reply[k] for k in ('ok','requested_actions','executed_actions','episode_actions') if k in reply})
# Optional feedback may be absent; never interpret absence as false or zero.
