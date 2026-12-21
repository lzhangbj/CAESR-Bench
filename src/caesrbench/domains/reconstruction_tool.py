"""Public tools for joint D2 reconstruction; never accesses private references."""
import argparse
import json
from pathlib import Path
from .animation_capture import parse_json
from .reconstruction_capture import load_reconstruction, materialize_reconstruction


TEMPLATE = '''"""Generic starting scene: replace shapes, materials and motion from images."""
import json
from pathlib import Path
from caesrbench.domains.reconstruction_sdk import Reconstruction, initial_context

def build_reconstruction(asset_dir):
    public = Path(asset_dir)
    assets = json.loads((public / "assets.json").read_text())
    contract = json.loads((public / "scene_contract.json").read_text())
    # Edit assets before creating Reconstruction: it computes their new hashes.
    context = initial_context(contract, assets)
    anchors = None
    if contract['reconstruction'].get('submission_version') == 'd2-reconstruction-v2':
        # Defaults apply only while using the optional SMPL rig. Rebind custom geometry.
        anchors = {t['target_id']: {'left_wrist': {'joint': 'joint_020'},
                                  'right_wrist': {'joint': 'joint_021'}} for t in contract['targets']}
    if contract['reconstruction'].get('landmark_policy'):
        from caesrbench.domains.reconstruction_surface_anchors import default_bindings
        anchors = default_bindings(contract, assets)
    result = Reconstruction(contract["interval"], assets, context, landmark_bindings=anchors)
    for target in contract["targets"]:
        aid = target["asset_id"]
        rig = result.assets[aid].get("rig")
        joints = {j["name"]: ([[1, 0, 0, 0]] * 2 if j["kind"] == "rotation" else
                  [max(j["limits"][0], min(j["limits"][1], 0)) if j["limits"] else 0] * 2)
                  for j in (rig or {}).get("joints", []) if j["kind"] != "fixed"}
        result.animation.register_articulated_motion(target["target_id"], aid,
            contract["interval"], [[0, 0, 0], [0, 0, 0]], [[1, 0, 0, 0]] * 2, joints)
    return result
'''


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(dest='command', required=True)
    for name in ('inspect', 'template', 'build', 'validate', 'preview', 'preview-batch', 'package', 'inspect-package'):
        cmd = commands.add_parser(name); cmd.add_argument('--public', required=True, type=Path)
        if name in ('template', 'build', 'preview', 'preview-batch'):
            cmd.add_argument('--output', required=True, type=Path)
        if name in ('build', 'package', 'inspect-package'):
            cmd.add_argument('--submission', required=True, type=Path)
        if name in ('validate', 'preview', 'preview-batch'):
            cmd.add_argument('--capture', required=True, type=Path)
        if name == 'preview':
            cmd.add_argument('--camera', required=True); cmd.add_argument('--time', required=True, type=float)
        if name == 'preview-batch':
            source = cmd.add_mutually_exclusive_group(required=True)
            source.add_argument('--observations', nargs='+')
            source.add_argument('--requests', type=Path)
            cmd.add_argument('--compare', action='store_true')
            cmd.add_argument('--overlay', action='store_true')
            cmd.add_argument('--timeout', type=float, default=1200)
    args = p.parse_args(argv)
    contract = parse_json((args.public / 'scene_contract.json').read_bytes())
    assets = parse_json((args.public / 'assets.json').read_bytes())
    if args.command in ('package', 'inspect-package'):
        from caesrbench.runtime.d2_reconstruction_submission import seal_package, inspect_package, validate_submission_policy
        # Export is an agent development action; packaging never runs a builder.
        if args.command == 'package':
            load_reconstruction(args.submission / 'reconstruction.json', contract, assets)
        operation = seal_package if args.command == 'package' else inspect_package
        validate_submission_policy(contract)
        print(json.dumps(operation(args.submission, contract['task_id']), indent=2))
    elif args.command == 'inspect':
        print(json.dumps({'task_id': contract['task_id'], 'design_version': contract['design_version'],
                          'interval': contract['interval'], 'targets': contract['targets'],
                          'reconstruction': contract['reconstruction']}, indent=2))
    elif args.command == 'template':
        args.output.parent.mkdir(parents=True, exist_ok=True)
        if args.output.exists():
            raise ValueError('Refusing to overwrite existing authored program')
        args.output.write_text(TEMPLATE)
    elif args.command == 'build':
        from .reconstruction_build import build
        build(args.submission, args.public, args.output)
    elif args.command == 'preview-batch':
        from .reconstruction_preview import batch_preview
        requests = ([{'observation': value} for value in args.observations] if args.observations
                    else parse_json(args.requests.read_bytes()))
        result = batch_preview(args.public, args.capture, requests, args.output,
                               compare=args.compare, overlay=args.overlay, timeout=args.timeout)
        print(json.dumps(result, indent=2))
        return 0 if result['complete'] else 1
    elif args.command == 'preview':
        from .reconstruction_preview import single_preview
        single_preview(args.public, args.capture, args.camera, args.time, args.output)
    else:
        load_reconstruction(args.capture, contract, assets)
        print(json.dumps({'valid': True, 'task_id': contract['task_id'], 'official_qualified': False}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
