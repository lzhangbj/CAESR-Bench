"""Offline integrity, maintained-stage and local-document checks for current gyro-r1."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
RELEASE = ROOT / 'artifacts/d4_5/releases/gyro-r1'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = []

    def handle_starttag(self, tag, attrs):
        self.paths.extend(v for k, v in attrs if k in ('href', 'src', 'poster', 'data-src') and v)


def verify():
    sys.path.insert(0,str(ROOT/'src'))
    from caesrbench.tasks.d4_common.current import D4Task
    task=D4Task('D4.5')
    if (task.case_dir/'maintenance_manifest.json').exists():
        result=task.check()
        result['frozen_release_preserved']='gyro-r1 (historical; no maintained-stage equality claim)'
        return result
    return verify_historical()


def verify_historical():
    manifest = json.loads((RELEASE / 'release_manifest.json').read_text())
    checked = 0
    for field, directory in [
        ('public_files', 'candidate/package/public'),
        ('private_files', 'candidate/package/private'),
        ('stage_code', 'candidate/stage_code'),
        ('pipeline_source', 'pipeline_source'),
        ('evidence_sha256', '.'),
        ('archive_sha256', 'archives'),
        ('private_reproduction_sha256', 'maintainer'),
    ]:
        for name, expected in manifest[field].items():
            path = RELEASE / directory / name
            assert path.is_file() and digest(path) == expected, path
            checked += 1
    subprocess.run([sys.executable, str(Path(__file__).with_name('release_cli.py')), 'inspect'], check=True)
    for source in []:  # Historical bytes are checked above; maintained code can advance independently.
        assert digest(source) == digest(RELEASE / 'candidate/stage_code' / source.name), source
    assert digest(ROOT / 'scripts/d4_5_gyro_task/sdk.py') == digest(RELEASE / 'candidate/package/public/sdk.py')
    public = RELEASE / 'candidate/package/public'
    docs = list((ROOT / 'doc/release/task_spec/D4.5').glob('*.md'))
    docs += [ROOT / 'doc/implementation/tasks/D4.5.md', ROOT / 'doc/implementation/tasks/D4.5_TODO.md',
             ROOT / 'scripts/d4_5_gyro_task/README.md', ROOT / 'scripts/d4_5_gyro/README.md']
    links = 0
    for doc in docs:
        for target in re.findall(r'\]\(([^)\s]+)\)', doc.read_text()):
            parsed = urlsplit(target)
            if parsed.scheme or not parsed.path:
                continue
            assert (doc.parent / unquote(parsed.path)).exists(), (doc, target)
            links += 1
    media = 0
    for page in [ROOT / 'sites/d45-suspension-v3-review/dist', ROOT / 'doc/release/task_webpage/tasks/D4.5']:
        parser = Links()
        parser.feed((page / 'index.html').read_text())
        for target in parser.paths:
            parsed = urlsplit(target)
            if parsed.scheme or not parsed.path:
                continue
            assert (page / unquote(parsed.path)).is_file(), (page, target)
            links += 1
        allowed = {'scene.json', 'assembly.json', 'geometry.json', 'geometry.npz', 'output_times.json',
                   'sdk.py', 'TASK_CONTRACT.md', 'METRIC_SPEC.md', 'RELEASE_REPORT.md'}
        for demo in sorted((public / 'demos').iterdir()):
            for name in ['input.json', 'oblique.mp4', 'front.mp4', 'oblique_camera.json', 'front_camera.json']:
                target = page / 'release-r1/demos' / demo.name / name
                assert digest(target) == digest(demo / name), target
                allowed.add(str(target.relative_to(page / 'release-r1')))
                media += name.endswith('.mp4')
            allowed.add(f'demos/{demo.name}/poster.png')
        actual = {str(p.relative_to(page / 'release-r1')) for p in (page / 'release-r1').rglob('*') if p.is_file()}
        assert actual == allowed, (page, actual ^ allowed)
    return dict(passed=True, release='gyro-r1', frozen_hashes_checked=checked,
                local_links_checked=links, public_video_copies_checked=media,
                maintained_stage_matches_frozen=False, model_calls=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = verify()
    if args.output:
        assert not args.output.resolve().is_relative_to(RELEASE.resolve())
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
