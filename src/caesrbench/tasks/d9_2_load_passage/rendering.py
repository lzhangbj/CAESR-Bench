"""Export compiled mesh coordinates, matching MuJoCo geom-local frames."""

from pathlib import Path


def export_meshes(model, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for i in range(model.nmesh):
        va = model.mesh_vertadr[i]
        fa = model.mesh_faceadr[i]
        with (directory / (model.mesh(i).name + ".obj")).open("w") as f:
            for v in model.mesh_vert[va : va + model.mesh_vertnum[i]]:
                f.write("v " + " ".join(map(str, v)) + "\n")
            for face in model.mesh_face[fa : fa + model.mesh_facenum[i]]:
                f.write("f " + " ".join(str(int(v) + 1) for v in face) + "\n")
    return directory
