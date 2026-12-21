from common import *
import numpy as np, concurrent.futures
from caesrbench.tasks.d4_3_cloth.geometry import audit


def one(row):
    require_writable_run()
    name = row["id"]
    dest = OUT / "geometry" / f"{name}.json"
    path = active_reference(name)
    digest = sha(path)
    if dest.exists():
        previous = json.loads(dest.read_text())
        if previous.get("source_sha256") == digest:
            return name
        history = OUT / "geometry/history"
        history.mkdir(parents=True, exist_ok=True)
        import shutil

        shutil.copy2(dest, history / (name + "_" + sha(dest)[:12] + ".json"))
    audit(path, dict(np.load(SOURCE / "bundle/scene/cloth_rest.npz")), dest)
    data = json.loads(dest.read_text())
    data["source_sha256"] = digest
    write(dest, data)
    return name


if __name__ == "__main__":
    with concurrent.futures.ProcessPoolExecutor(max_workers=3) as pool:
        for name in pool.map(one, json.loads((OUT / "plan.json").read_text())["cases"]):
            print("GEOMETRY", name, flush=True)
