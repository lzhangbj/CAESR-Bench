# Runtime — D12.3

Default development contract. The effective budget and fixed deadline are stated in the session preface. An explicitly configured diagnostic budget replaces the default below; it never changes the hidden-case limit.

## Time and completion

The active development budget is **3600 seconds**. One deadline is fixed when development starts and stated in the session preface; run caesrbench-time to query it. Coding, local computation, simulation, rendering, target interaction where available, transfers, reset, validation and submission consume this clock. Provisioning and generic runtime warmup precede it; target startup after development starts is charged. Reset, rewind, retry, compaction and process restarts never renew it. One reminder line appears in a command's output about 10 minutes before the deadline; there are no other notices.

Save the required artifact at **/work/submission/estimator.zip**, then explicitly run **caesrbench-submit** before the deadline. public-check only checks format/packaging and does not submit. A rejected submit can be repaired within the same deadline. Acceptance freezes the selected bytes; it does not end development or target access: you may keep working and submit again, the last accepted submission is evaluated, and a rejected one never replaces it. Prose, SDK finish/end_episode and local Session.finalize are not accepted submissions. How the session ends, and when caesrbench-finish is allowed, is stated in the session preface; if nothing has been accepted when the session ends, the current content of /work/submission is submitted automatically once and must still pass the packaging check to count. Reserve time to validate and submit. Expiry stops running commands; no post-deadline edits are accepted.

Each hidden case has a separate fixed **1200-second** active wall limit including program/target initialization, computation, simulation, rendering, transport and output. Hidden reset is disabled; retries never renew it. Hidden cases are evaluated only after development closes.

## Workspace and tools

- /public is read-only. Read /public/TASK.md first, then /public/INTERFACE.md as needed.
- /work is writable and is the initial command directory. Put outputs, copied source, caches and submissions there. /tmp is temporary scratch.
- Commands run in an ordinary shell. Available commands: caesrbench-time, caesrbench-submit, caesrbench-finish, public-check, target-session. Look at images with your own image-reading ability; extract video frames locally before inspecting pixels.
- Use Python for large JSON queries. Compaction does not renew time.
- The runtime supplies Python, numerical dependencies, a compiler where needed, and /opt/blender/blender. Exact Blender version: **4.5.3 LTS**. Python wrappers configure public package imports and the assigned GPU. Do not install another runtime or change the assigned device.
- Read requirements.txt where present for numerical pins. Local source copies may be imported by inserting /work/your-copy (or its src directory) at the front of sys.path inside Python.
- External network and model APIs (apart from the proxy used by the agent CLI itself for its model service, and the rehearsal target through the task FileClient and target-session), additional agents, host files/secrets and private target files are unavailable. Local loopback services described in INTERFACE.md are permitted.

## Resources and stages

Development uses two units: your container and the standing rehearsal target. Target start-up and execution of rehearsals consume the existing development deadline. After accepted submission and development cleanup, the same frozen program runs on five hidden cases sequentially, with all three fields changed in each. Each case has fresh program and target units.

Each unit has 16 vCPU, 32 GiB RAM, 1 exclusive NVIDIA H100 80 GB GPU and a 64 GiB workspace; the runtime and /public are read-only. All child processes share that unit. The workspace is a fixed-size volume: writes fail when it is full; nothing is terminated. Formal RGB uses Cycles CUDA, 64 samples and GPU OpenImageDenoise. No silent CPU fallback is permitted.

Local timers are conveniences; the controller deadline is authoritative. Simulator, renderer or transport faults are infrastructure failures, not physical evidence or a correctness signal. Formatting checks never reveal hidden truth or scores.
