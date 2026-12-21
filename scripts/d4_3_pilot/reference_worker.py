from pathlib import Path
import os, json, sys, shutil, gc, traceback

sys.path.insert(0, "/stage/review/native")
import numpy as np
from reference import simulate

ROOT = Path("/stage/review")
OUT = Path("/work/results")
OUT.mkdir(parents=True, exist_ok=True)
Path("/tmp/native").mkdir(parents=True, exist_ok=True)
failed = []
for j in json.loads((ROOT / "job.json").read_text())["jobs"]:
    dest = OUT / j["name"]
    dest.mkdir()
    scene = Path("/tmp/scenes") / j["name"]
    shutil.copytree(ROOT / "scene", scene)
    p = json.loads((scene / "physics.json").read_text())
    p["diagnostic_max_iter"] = j["cap"]
    (scene / "physics.json").write_text(json.dumps(p))
    saved = [os.dup(1), os.dup(2)]
    try:
        with (dest / "native.log").open("w") as log:
            os.dup2(log.fileno(), 1)
            os.dup2(log.fileno(), 2)
            result = simulate(
                scene,
                dict(np.load(ROOT / "cases" / j["case"] / "controls.npz")),
                dest / "states.npz",
                workspace=Path("/tmp/native") / j["name"],
            )
        (dest / "completion.json").write_text(json.dumps(result, indent=2) + "\n")
    except Exception:
        (dest / "failure.txt").write_text(traceback.format_exc())
        failed.append(j["name"])
    finally:
        for fd, backup in zip([1, 2], saved):
            os.dup2(backup, fd)
            os.close(backup)
    gc.collect()
    print("DONE", j["name"], flush=True)
(OUT / "summary.json").write_text(json.dumps(dict(failed=failed)))
sys.exit(bool(failed))
