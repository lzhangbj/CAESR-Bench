"""Public instructions for the versioned joint-reconstruction case contract."""
import json
from pathlib import Path


from caesrbench.runtime.scene_instructions import QUALITY_GUIDANCE

QUALITY_OBJECTIVE = ("Your objective is to produce the highest-quality reconstruction you can achieve\n"
                     "within the available resources. Reconstruct all required geometry, appearance,\n"
                     "continuous motion and in-scope surroundings.\n\n" + QUALITY_GUIDANCE)


def with_quality_objective(text):
    if QUALITY_OBJECTIVE in text:
        return text
    heading, separator, body = text.partition('\n\n')
    if not heading.startswith(tuple('# D2.' + str(i) + ' ' for i in range(1, 6))) or not separator:
        raise ValueError('Expected a D2 task heading')
    return heading + '\n\n' + QUALITY_OBJECTIVE + '\n\n' + body


SUBMISSION_INSTRUCTIONS = 'Submit reconstruction.json containing the serialized d2-reconstruction-v1 SDK\nscene with assets, animation and context, plus summary.md and the hashed\nsubmission.json manifest. The Reconstruction SDK exposes .animation for continuous\nmotion and .to_capture() for numeric output. Generate and export the scene within\ndevelopment time. An optional build_reconstruction.py may be used during development;\nno submitted program executes after acceptance and there is no separate build stage.\nUse reconstruction_tool to inspect, build/export, validate, preview and package.\nSubmitted video is not the scene.'


def migrate_submission_prompt(text):
    """Replace only legacy transport instructions; preserve task-specific scoring prose."""
    start = text.find("Submit build_reconstruction.py defining build_reconstruction(asset_dir).")
    if start >= 0:
        end = text.find("Read the installed interface", start)
        if end < 0:
            raise ValueError("Unrecognized legacy submission instructions")
        text = text[:start] + SUBMISSION_INSTRUCTIONS + "\n" + text[end:]
    for old in ("Development, build and judge", "Development, preparation and judge",
                "Development,\npreparation and judge"):
        text = text.replace(old, "Development and judge")
    return text


def prompt_text(contract):
    if contract.get('reconstruction', {}).get('submission_version') == 'd2-reconstruction-v2':
        return flexible_human_prompt(contract)
    task = contract['task_id']
    if task == 'D2.3':
        return with_quality_objective(hand_object_prompt())
    context = ('Reconstruct the surrounding static scene inside the declared context bounds. '
               'The road-plane reference fixes metric coordinates; it is not an answer for road appearance or curbs.'
               if contract['reconstruction']['context_mode'] == 'reconstruct' else
               'Any context geometry supplied in the contract is fixed. It receives no reconstruction credit. '
               'If no context mesh is supplied, background reconstruction is outside the target scope.')
    motion = ('All reference translation and rotation breakpoints are among the input times; '
              'use piecewise-linear translation and shortest-path quaternion SLERP.' if task == 'D2.1' else
              'Recover continuous motion between observations. Input times are evidence, not guaranteed motion breakpoints.')
    if task == 'D2.1' and contract.get('motion_policy', {}).get('allowed_knot_times') is not None:
        motion = ('Allowed motion-knot times in seconds: ' +
                  json.dumps(contract['motion_policy']['allowed_knot_times']) +
                  '. Use piecewise-linear translation and shortest-path quaternion SLERP between these knots. '
                  'Additional observations do not permit extra motion breakpoints. Poses and geometry remain unknown.')
    acquisition = ('Use the frozen acquisition schedule: some timestamps have one view and others have two. '
                   'Camera calibration and exact image timestamps are supplied.'
                   if contract.get('acquisition', {}).get('profile') in ('sparse19','knots14') else
                   'All selected input views are supplied at each selected timestamp group; use each image\'s actual exposure time.')
    if task == 'D2.2' and contract.get('acquisition'):
        acquisition = 'Use the frozen timestamp-to-camera schedule in scene_contract.json and the actual exposure times in observations.json.'
    physics = ''
    if task == 'D2.2' and contract.get('physics_priors'):
        physics = ('Verified physics priors: ' + json.dumps(contract['physics_priors'], sort_keys=True) +
                   '\nThese are priors only. Submit the reconstructed 4D scene; authored animation is acceptable. '
                   'No parameter submission, simulator replay or physics-recovery score is required.')
    geometry = ('This case requires closed, consistently wound convex triangle surfaces for target objects. '
                'Retopology is allowed within the declared bounds.'
                if any(rule.get('require_convex') for rule in contract['reconstruction']['assets'].values()) else '')
    rendering = ('Preview and judge RGB use Blender Cycles on a CUDA GPU with the render_settings '
                 'disclosed in scene_contract.json and scoring_policy.json. CPU fallback is prohibited. '
                 'Supplied real photographs retain their source appearance; the rendering policy does not '
                 'make unreviewed photographic references qualified.'
                 if contract.get('renderer') == 'blender-cycles-v1' else
                 'This explicitly selected CPU triangle fixture is for engineering tests only.')
    text = f'''# {task} — Joint geometry, appearance and motion reconstruction

Reconstruct the target objects' geometry, appearance and continuous motion from
the calibrated images in observations.json. Read scene_contract.json, cameras.json,
assets.json and the installed reconstruction interface. {acquisition}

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

{context}
{motion}
{geometry}
{physics}
{rendering}
Do not infer object shape or pose from source names or obtain withheld source data.
Use only the mounted public observations and generic assets as target evidence.

{SUBMISSION_INSTRUCTIONS}
Read interface/README.md for exact command syntax and submission acceptance.
Read scoring_policy.json for public component weights and metric scales.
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
judge limits are given by the runtime budget and controller;
an unqualified case budget is not an official resource allocation.
'''
    return with_quality_objective(text)


def write_prompt(public):
    public = Path(public)
    text = prompt_text(json.loads((public / 'scene_contract.json').read_text()))
    (public / 'TASK.md').write_text(text)
    return text


def flexible_human_prompt(contract):
    if contract['task_id'] != 'D2.4':
        raise ValueError('Flexible human prompt requires D2.4')
    text = """# D2.4 — Reconstruct both people's 4D shape, appearance and motion

Reconstruct both people from all calibrated public photographs over [0,3] seconds.
Read observations.json, cameras.json, target_identities.json, scene_contract.json,
scoring_policy.json and interface/D24_RECONSTRUCTION.md. Use each actual exposure time.
Deliver a complete editable 4D scene, including body/clothing geometry, appearance
and continuous motion. t0 wears a gray shirt/black trousers; t1 wears a patterned
blue-gray shirt/tan trousers. The background is outside the reconstruction scope.

SMPL assets and shape bases are optional references, not required geometry or rigs.
You may replace meshes, change topology and skinning, create custom rigs, and add
clothing/hair meshes within each person's asset. Keep t0/a0 and t1/a1 identities.
Image textures and UV mapping are supported via mesh-capture-v6-image-dev. Embed
RGB PNGs with embedded_textures.promote/add_texture. Follow the public allocation
limits rather than template correspondence. Bind each person's left/right wrists
semantically to its own rig joints or surface triangles; see the interface examples.

Repeatedly render and compare against the supplied images across cameras and times.
Use the public scoring criteria to guide improvements in shape, appearance, motion
and occlusion. Do not mistake valid packaging or roughly positioned bodies for a
high-quality reconstruction. Preserve your best candidate as you experiment.
Use only public observations as target evidence; withheld source episodes, fitted
answers and hidden references are prohibited. General tools/models may be acquired
through the provided tools within the budget; no hidden evaluation feedback exists.

Submit reconstruction.json (d2-reconstruction-v2: assets, animation, context and
landmark_bindings), summary.md and the hashed submission.json manifest. Export and
validate within development time, then explicitly submit. No submitted program runs
after acceptance. Textures are contained in reconstruction.json. A video is not a scene.

Overall = 100 * (0.25*S + 0.25*M + 0.25*R + 0.15*T + 0.10*I).
S: visible-person silhouette IoU inside reviewed support, equal weight per person.
M: reviewed wrist reprojection with pixel uncertainty; semantic anatomical bindings.
R: mean per-pixel encoded-sRGB credit within each person, then equal across people.
The region is the union of predicted/reviewed foreground intersected with reviewed
support. Ownership mismatch has pixel error 1; missing geometry earns zero.
T: supported same-camera wrist displacement secants with propagated endpoint uncertainty.
I: visible ordinal front/back order on reviewed regions, not metric contact.
RGB credit is 2^(-(pixel_MAE/0.1)^2). Motion/temporal credit is
2^(-(max(error-uncertainty,0)/scale)^2), at 5 pixels and 20 pixels/second.
Reviewed masks include hair/clothing and exclude uncertain boundaries. Scoring uses
held-out times through calibrated cameras; no claim is made about exact hidden
surfaces, full world-space pose or physical contact. Missing predictions earn zero;
missing required references are unavailable without weight redistribution.

Preview and judge use Blender 4.5.3 LTS, Cycles CUDA, 64 samples, Standard transform,
no denoising or motion blur. The public policy gives exact settings and resource
limits. You have 6000 active development seconds; keep enough time to validate and
submit your best scene. This successor is an unofficial pilot candidate; official
launch requires admission of the exact case, controller and runtime.
"""
    if contract['reconstruction'].get('landmark_policy'):
        text = text.replace('semantically to its own rig joints or surface triangles; see the interface examples.',
            'to fixed local patches of rendered vertices (mesh/vertices/weights). Bare joint\n'
            'origins are not accepted. Read landmark_policy and the interface examples.')
    return with_quality_objective(text)


def hand_object_prompt():
    """Current reviewed hand/object scope; no synthetic-surface instructions."""
    return """# D2.3 — Hand and articulated-object reconstruction

Reconstruct both hands and the hinged box from all calibrated public photographs.
Read observations.json, cameras.json, scene_contract.json, assets.json,
object_fiducials.json, scoring_policy.json and the installed reconstruction interface.
Use each image's actual exposure time and the fixed calibrated world frame.

assets.json contains generic starting templates, not the exact target shapes.
Infer subject-specific hand shape, permitted surface corrections, box geometry,
materials, root/finger motion and box articulation. Keep t_left/a_left,
t_right/a_right and t_object/a_object identities, canonical frames and the declared
rig/topology and geometry bounds. shape_bases/ contains generic shape priors, not
target parameters. Hands retain their template topology and rigs; the two box
parts may have replacement topology within the contract. Full body and background
are outside reconstruction scope. Numeric meshes use per-face colors, roughness
and metallic materials; external image textures and arbitrary shaders are unsupported.

Recover continuous motion between observations; input times are not guaranteed
motion breakpoints. The SDK uses linear translation/scalar interpolation and
shortest-path quaternion SLERP. Geometry, appearance and motion must describe
one coherent editable scene, not independent frame predictions.

Submit reconstruction.json (d2-reconstruction-v1: assets, animation, context),
summary.md and the hashed submission.json manifest. The Reconstruction SDK exposes
.animation and .to_capture(). Generate/export, validate, preview and package during
development, then explicitly submit before the deadline. Packaging alone does not
submit. No submitted program executes after acceptance; there is no separate build
stage. The complete package is limited to 512 MiB. A video is not a scene.

Overall = 100 × (0.25S + 0.25M + 0.25R + 0.15T + 0.10I).
S: visible target silhouette IoU inside reviewed image support.
M: reviewed hand-image landmark reprojection and nominal object-fiducial position.
R: mean per-pixel encoded-RGB credit inside reviewed foreground support.
T: hand-image displacement secants and nominal object-fiducial world secants.
I: reviewed local front/back order, not metric physical contact.
S/M/R/T average target scores equally across the two hands and box. RGB support
is the union of predicted and reference foreground within reviewed support;
ownership mismatch has pixel error 1. I averages the supported ordinal events.
Position/motion credit is q(e,s,u) = 2^(-(max(e-u,0)/s)^2).
Hand scales are 5 px and 20 px/s; object scales are 0.03 m and 0.2 m/s.
RGB uses q(pixel_MAE,0.1,0). Public fiducials contain static offsets/conventions,
not trajectories. Follow scoring_policy.json for exact scales and obligations.
Missing predictions earn zero without redistributing weights. Fitted source meshes
are not complete physical surface truth. No hidden-reference feedback is available.

Preview and judge use Blender 4.5.3 LTS / Cycles CUDA, 64 samples, two rendering
threads, Standard view transform and no denoising. CUDA failure has no CPU fallback.
Use the mounted public observations and generic assets as target evidence; obtaining
the source episode, private fits or hidden labels is prohibited. General tools and
documentation are available through the controlled network within the budget.
Development has 6000 active seconds and judging 1800; the public budget and
controller specify resources and acceptance. A current source candidate requires
separate hosted admission before an official benchmark run.
"""
