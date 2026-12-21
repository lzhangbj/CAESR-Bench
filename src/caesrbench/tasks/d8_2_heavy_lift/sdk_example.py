"""Minimal protocol example; a legal action is not a guaranteed safe action."""
from c3_client import Client, observation_from
client=Client()
obs=observation_from(client.observe())
action = client.action(pelvis_height_m=[.79], pelvis_lean_rad=[0.,0.], support_shift_m=[0.,0.], upper_target_rad=obs['servo_target_rad'][12:])
reply=client.step(action)
print({k:reply[k] for k in ('ok','requested_actions','executed_actions','episode_actions') if k in reply})
# Optional feedback may be absent; never interpret absence as false or zero.
