# Runtime — D11.1

Default development contract. The effective budget and fixed deadline are stated in the session preface. An explicitly configured diagnostic budget replaces the default below; it never changes the hidden-case limit.

## Time and completion

The active development budget is **3600 seconds**. One deadline is fixed when development starts and stated in the session preface; run caesrbench-time to query it. Coding, local computation, simulation, rendering, target interaction where available, transfers, reset, validation and submission consume this clock. Provisioning, generic runtime warmup and target startup precede it; the live target is already running and ready when the session starts. `remaining_s` in target replies never exceeds the time left in the session. After the deadline, or once the target has ended, a target call returns a reply with `ok: false` and `error` `deadline_passed` or `target_closed`; a malformed request returns `invalid_request`. Reset, rewind, retry, compaction and process restarts never renew it. One reminder line appears in a command's output about 10 minutes before the deadline; there are no other notices.

Save your modified simulator package at **/work/submission/sim/**, then explicitly run **caesrbench-submit** before the deadline. public-check only checks structure and Python syntax and does not submit. A rejected submit can be repaired within the same deadline. Acceptance freezes the selected bytes; it does not end development or target access: you may keep working and submit again, the last accepted submission is evaluated, and a rejected one never replaces it. Prose, SDK finish/end_episode and local Session.finalize are not accepted submissions. How the session ends, and when caesrbench-finish is allowed, is stated in the session preface; if nothing has been accepted when the session ends, the current content of /work/submission is submitted automatically once and must still pass the format check to count. Reserve time to validate and submit. Expiry stops running commands; no post-deadline edits are accepted.

Only the accepted simulator package is evaluated: it is run on action sequences you have not seen, and every evaluation sequence has a wall-time limit of about 5 times what the unmodified public simulator needs. Local trajectories and images are reasoning aids. There is no action-efficiency or operation-success bonus.

## Workspace and tools

- /public is read-only. Read /public/TASK.md first, then /public/INTERFACE.md as needed.
- /work is writable and is the initial command directory. Put outputs, copied source, caches and submissions there. /tmp is temporary scratch.
- Commands run in an ordinary shell. Available commands: caesrbench-time, caesrbench-submit, caesrbench-finish, public-check. Look at images with your own image-reading ability; extract video frames locally before inspecting pixels.
- Use Python for large JSON queries. Compaction does not renew time.
- The runtime supplies Python, numerical dependencies, a compiler where needed, and /opt/blender/blender. Exact Blender version: **4.5.3 LTS**. Python wrappers configure public package imports and the assigned GPU. Do not install another runtime or change the assigned device.
- Read requirements.txt where present for numerical pins. Local source copies may be imported by inserting /work/your-copy (or its src directory) at the front of sys.path inside Python.
- External network and model APIs (apart from the proxy used by the agent CLI itself for its model service, and the live target through the task FileClient), additional agents, host files/secrets and private target files are unavailable. Local loopback services described in INTERFACE.md are permitted.

## Resources and stages

One development unit and one separately isolated target unit run concurrently. Both close before independent numeric judging.

Each unit has 16 vCPU, 32 GiB RAM, 1 exclusive NVIDIA H100 80 GB GPU and a 64 GiB workspace; the runtime and /public are read-only. All child processes share that unit. The workspace is a fixed-size volume: writes fail when it is full; nothing is terminated. Formal RGB uses Cycles CUDA, 8 samples and GPU OpenImageDenoise. No silent CPU fallback is permitted.

Local timers are conveniences; the controller deadline is authoritative. Simulator, renderer or transport faults are infrastructure failures, not physical evidence or a correctness signal. Formatting checks never reveal hidden truth or scores.
