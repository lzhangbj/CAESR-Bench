# D2.2 — Joint geometry, appearance and motion reconstruction

Your objective is to produce the highest-quality reconstruction you can achieve
within the available resources. Reconstruct all required geometry, appearance,
continuous motion and in-scope surroundings.

A structurally valid submission is a prerequisite, not the completion criterion.
Save and validate a minimal candidate early, then improve all required aspects
using the public evidence and permitted tools. Preserve your best valid candidate.
Continue while further work reasonably promises meaningful improvement and enough
time remains to finalize safely. Use the whole development time: keep improving and resubmit whenever a candidate is
better, until the deadline. End earlier with `caesrbench-finish` only if you are
sure nothing more can be improved (it works only after a submission has been
accepted). Explain remaining limitations
in summary.md. Reserve time for validation, packaging and explicit submission.
Saving, packaging, validation and checkpoints alone do not submit. Run
caesrbench-submit before the deadline; the last accepted submission is the one evaluated.

Reconstruct the target objects' geometry, appearance and continuous motion from
the calibrated images in observations.json. Read scene_contract.json, cameras.json,
assets.json and the installed reconstruction interface. Use the frozen timestamp-to-camera schedule in scene_contract.json and the actual exposure times in observations.json.

assets.json contains generic starting templates, not the exact target shapes.
Where target_identities.json is supplied, its image-space examples identify targets
without supplying their 3D poses.
Infer target dimensions, permitted shape corrections, materials, placements,
orientation and articulation. Keep target and asset IDs, canonical frames and
rig conventions. Follow the explicit geometry bounds in scene_contract.json.
Where shape_bases/ exists, its README explains root centering and shape parameters.
Use the material schemas enabled in the reconstruction policy. Numeric meshes
support per-face colors, roughness and metallic values. When enabled, the
mesh-capture-v5-procedural-dev schema adds bounded noise textures anchored to
per-corner rest coordinates. External image textures and arbitrary shaders are unsupported.

Any context geometry supplied in the contract is fixed. It receives no reconstruction credit. If no context mesh is supplied, background reconstruction is outside the target scope.
Recover continuous motion between observations. Input times are evidence, not guaranteed motion breakpoints.
This case requires closed, consistently wound convex triangle surfaces for target objects. Retopology is allowed within the declared bounds.
Verified physics priors: {"angular_damping": 0.0, "collisions": "closed convex target meshes identical to visible surfaces; fixed table and continuous triangle-mesh track", "contact_model": {"normal": "finite-stiffness spring and damper", "per_body_damping_N_s_m": 200.0, "per_body_stiffness_N_m": 100000.0, "scope": "Solver contact compliance; body linear/angular damping and restitution parameters remain zero."}, "export_samples_per_second": 480, "gravity_m_s2": [0.0, 0.0, -9.81], "initial_angular_velocity_rad_s": [0.0, 0.0, 0.0], "initial_linear_velocity_m_s": [0.0, 0.0, 0.0], "linear_damping": 0.0, "mass_distribution": "Uniform solid mesh mass properties for all", "motion": "gravity and passive contact forces between rigid bodies only; no hidden actuation", "restitution": 0.0, "scope": "prior information only; authored animation accepted; no parameter recovery or simulator replay required", "simulation_step_seconds": 1.6276041666666666e-05, "simulation_steps_per_second": 61440, "tabletop": "frictional", "track": {"lateral_friction": 0.0, "rolling_resistance": 0.0, "spinning_resistance": 0.0}, "version": "d2.2-compliant-contact-priors-experiment-v1"}
These are priors only. Submit the reconstructed 4D scene; authored animation is acceptable. No parameter submission, simulator replay or physics-recovery score is required.
Preview and judge RGB use Blender Cycles on a CUDA GPU with the render_settings disclosed in scene_contract.json and scoring_policy.json. CPU fallback is prohibited. Supplied real photographs retain their source appearance; the rendering policy does not make unreviewed photographic references qualified.
Do not infer object shape or pose from source names or obtain withheld source data.
Use only the mounted public observations and generic assets as target evidence.

Submit reconstruction.json containing the serialized d2-reconstruction-v1 SDK
scene with assets, animation and context, plus summary.md and the hashed
submission.json manifest. The Reconstruction SDK exposes .animation for continuous
motion and .to_capture() for numeric output. Generate and export the scene within
development time. An optional build_reconstruction.py may be used during development;
no submitted program executes after acceptance and there is no separate build stage.
Use reconstruction_tool to inspect, build/export, validate, preview and package.
Submitted video is not the scene.
Read interface/README.md for exact command syntax and submission acceptance.
Read category_scoring.json for active category/leaf weights and scoring_policy.json for measurement scales. Its old aggregate weights are diagnostic only.
When geometry_metric.version is d2-d1-soft-surface-v1, target geometry uses the mean soft
surface F-score at 0.25%, 0.5% and 1% of each disclosed frozen reference scale.
At each band b, precision and recall average exp(-distance/b) in the two surface
directions; their harmonic mean is the soft F-score. Required assets have equal
geometry weight. The geometry_m legacy scale does not replace these bands.
If rigid_frame_policy is declared, rigid geometry is centered at its integrated
surface centroid and compared in world orientation at the disclosed image time.
Rigid motion measures world surface-centroid positions and rotation relative to
that same anchor. No fitted alignment is performed. Anchor orientation affects
geometry; shape changes can also affect the surface-centroid trajectory.
Rigged targets retain their declared skeleton conventions. These score frames
do not relax the submitted geometry bounds or the interpolation contract.

Evaluation separates geometry, world-space pose/articulation, target appearance,
temporal behavior and supported interactions. Reconstructed surroundings receive
a separate score where required. Novel views, novel times and their combination
are distinguished. Unsupported references do not imply perfect credit. Development and
judge limits are given by the runtime budget in /public/budget.json;
an unqualified case budget is not an official resource allocation.

The active three-category score is defined in category_scoring.json.

During development the container has no network access except the proxy that the agent CLI uses for its model service; downloads, package indexes, web search and web fetch are unavailable. Judging runs later in a fresh container without any network. Use the provided tools, dependencies, documentation and generic models. Use only public observations as target evidence. Source episodes, private fitted assets/motion and held-out labels are prohibited, including mirrors/services. Judging executes only trusted numeric-scene code.

Read budget.json for the bound stage limits. The development deadline is fixed when the session starts; caesrbench-time shows it and the time remaining, and nothing extends it. The submission limit is 512 MiB. The last accepted submission is the one evaluated; if none has been accepted when the session ends, the content of /work/submission is submitted automatically.
