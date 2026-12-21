"""Minimal protocol example; a legal action is not a guaranteed safe action."""
from c3_client import Client, observation_from
client=Client()
obs=observation_from(client.observe())
action = {field.name: obs[field.name + '_servo_target'] for field in client.spec.actions}
reply=client.step(action)
print({k:reply[k] for k in ('ok','requested_actions','executed_actions','episode_actions') if k in reply})
# Optional feedback may be absent; never interpret absence as false or zero.
