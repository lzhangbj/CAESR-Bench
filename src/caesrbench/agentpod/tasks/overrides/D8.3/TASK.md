# D8.3 v5 — r3.1 engineering candidate

Fly the fixed unpowered approach around the published terrain, land northbound, then stop legally on the runway. Wind is 4 m/s toward world east; airspeed, world ground velocity and horizontal body-lateral ground velocity differ. The task is instrument-assisted flight control/trajectory optimization in one known scene. Submit fixed actions for independent replay.

Three checkpoints: first-wheel touchdown location, first-wheel touchdown quality after confirmation, and current legal rollout stop. Read EVALUATION.md for independent credit, retained events, failures and stopping. Read INTERFACE.md and the public JSON files for six normalized actuator commands, sensors and submission. Development is limited only by the wall-clock deadline fixed when the session starts (stated in the session preface and shown by `caesrbench-time`; nothing extends it); final limit 20000 actions at 50 ms, service limit 1200 s. Quality-confirmation 0.1 s remains an engineering candidate pending reference validation.

Use the natural ridge defined in terrain_r3.py and VISUAL_R3.md. The aircraft and flat airfield use the approved r3.1 appearance. This candidate is engineering-checked; full reference qualification and new agent difficulty runs are explicitly deferred. Historical v4 runs retain their original rules and results.
