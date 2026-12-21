"""D5.2 packaging over the existing isolated shared file/terminal/image tools."""

import hashlib, json, math, tempfile
from pathlib import Path
from caesrbench.tasks.c2_common.submission import MAX_SUBMISSION_BYTES
from caesrbench.tasks.d4_3_cloth.cluster_tools import ClusterDevelopmentTools, WORK_ROOT


def validate(path):
    path = Path(path)
    from caesrbench.tasks.c2_common.submission import check, MAX_SUBMISSION_BYTES
    receipt = check(path, max_bytes=MAX_SUBMISSION_BYTES, kind='cuda_plugin',
                    required_files=['contact.cu', 'params.json', 'summary.md'])
    files = receipt['files']
    params = json.loads((path / "params.json").read_text())
    if not isinstance(params, dict):raise ValueError("params.json must contain an object")
    mu = params.get("friction")
    if (
        type(mu) not in (int, float)
        or not math.isfinite(mu)
        or mu < 0
        or params.get("state") not in ("stateless", "stateful")
    ):
        raise ValueError("Invalid friction/state params")
    return dict(valid=True, files=files, params=params, correctness_evaluated=False)


class Tools(ClusterDevelopmentTools):
    async def guest(self, argv, seconds=None):
        return await super().guest(
            argv, self.remaining() if seconds is None else min(self.remaining(), seconds)
        )

    async def public_check(self):
        with tempfile.TemporaryDirectory(dir=self.output) as t:
            path = Path(t) / "submission"
            await self.backend.get_directory(
                WORK_ROOT + "/submission", path, max_bytes=MAX_SUBMISSION_BYTES, submission=True
            )
            r = validate(path)
        return dict(valid=True, accepted=False, files=len(r["files"]), correctness_evaluated=False,checked=["package","entrypoints","friction/state ABI"],not_checked=["compile/load","execution","accuracy"])

    async def freeze(self, destination):
        async with self._lock:
            if self.frozen or self.remaining() <= 0:
                raise ValueError("Submission closed/deadline")
            destination = Path(destination)
            if destination.exists():
                raise ValueError("Submission already exists")
            with tempfile.TemporaryDirectory(dir=destination.parent) as t:
                path = Path(t) / "submission"
                await self.backend.get_directory(
                    WORK_ROOT + "/submission", path, max_bytes=MAX_SUBMISSION_BYTES, submission=True
                )
                r = validate(path)
                from caesrbench.tasks.c2_common.lifecycle import accept_staged
                accept_staged(path,destination,r,deadline=self.deadline)
            self.frozen = True
            self.backend._artifact_frozen = True
            return r

    async def execute(self,action):
        if action.get('type')=='exec' and action.get('argv',[None])[0]=='c2-public-test':
            action=dict(action,argv=['run_demo',*action['argv'][1:]])
        return await super().execute(action)

    async def public_test(self,demo,timeout_seconds=None):
        corpus=json.loads((self.public/'corpus.json').read_text())
        if demo not in corpus['demo_cases']:raise ValueError('Declared public demo required')
        # All parsing and candidate invocation remain inside the isolated guest.
        script="""import json,pathlib,subprocess,sys
case=sys.argv[1];out=sys.argv[2];p=json.loads(pathlib.Path('/work/submission/params.json').read_text())
info=json.loads((pathlib.Path('/public/demos')/case/'case.json').read_text())
subprocess.run(['python','/public/sdk/compile_plugin.py','/work/submission/contact.cu',out+'/build'],check=True)
subprocess.run(['python','/public/sdk/simulate.py','--root',out+'/result','--case',info['native_shape_id'],'--control','/public/demos/'+case+'/controls.json','--plugin',out+'/build/candidate.so','--friction',str(p['friction']),'--state',p['state']],check=True)
"""
        return await self.guest(['python','-c',script,demo,'/work/public-demo-'+str(self.sequence)], min(1250, self.remaining(), timeout_seconds if timeout_seconds is not None else self.remaining()))

    async def preview(self, *args, **kwargs):
        raise ValueError(
            "D5.2: inspect public videos or your own exported trajectories"
        )

    async def video_frame(self, *args, **kwargs):
        raise ValueError("Use ffmpeg as documented in /public/DEVELOPMENT.md")
