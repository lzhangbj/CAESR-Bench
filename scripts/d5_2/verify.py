"""Model-free integrity checks for the current package, SDK source and references."""

# Keep direct CLI execution and package imports consistent.
if __package__ in (None, ""):
    import sys
    from pathlib import Path
    sys.path[:0] = [str(Path(__file__).resolve().parents[2]), str(Path(__file__).resolve().parents[2] / "src")]

import hashlib
from pathlib import Path
from scripts.d5_2.common import ROOT, SPEC, public_binding, read_json


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify_package():
    binding = public_binding()
    package = ROOT / binding["public_package"]
    manifest = read_json(ROOT / binding["manifest"])
    actual = {str(p.relative_to(package)) for p in package.rglob("*") if p.is_file()}
    if actual != set(manifest):
        raise ValueError(
            "Public package file inventory differs from the pinned manifest"
        )
    for relative, expected in manifest.items():
        if digest(package / relative) != expected:
            raise ValueError(f"Public package hash mismatch: {relative}")
    if (
        digest(package / "native/uipc/_native/libuipc_backend_cuda.so")
        != binding["support_sha256"]
    ):
        raise ValueError("Support binary differs from current pointer")
    sdk = Path(__file__).resolve().parent / "sdk"
    for source in sdk.iterdir():
        if source.is_file() and digest(source) != digest(package / "sdk" / source.name):
            raise ValueError(
                f"Maintained SDK source differs from delivered bytes: {source.name}"
            )
    if digest(Path(__file__).with_name("metric.py")) != digest(
        package / "sdk/metric.py"
    ):
        raise ValueError("Scorer differs from the delivered scorer")
    references = read_json(SPEC / "FIXED_CANDIDATE_CURRENT.json")["reference"]
    for case, entry in references.items():
        for name, expected in entry["files"].items():
            if digest(ROOT / entry["path"] / name) != expected:
                raise ValueError(f"Fixed reference hash mismatch: {case}/{name}")
    return dict(
        passed=True,
        public_files=len(manifest),
        reference_cases=len(references),
        support_sha256=binding["support_sha256"],
        model_calls=0,
        gpu_allocations=0,
    )


def verify_native():
    """Check current link inputs and response boundary without compiling or GPU work."""
    artifact = ROOT / "artifacts/d5_2"
    build = artifact / "performance_20261023/build_v2"
    plugin = artifact / "plugin_20261023/build_v1"
    package = ROOT / public_binding()["public_package"]
    expected = public_binding()["support_sha256"]
    if digest(build / "libuipc_backend_cuda.so") != expected:
        raise ValueError("Current native build differs from delivered support")
    link = read_json(build / "link.json")["command"]
    inputs = [Path(x) for x in link if x.endswith((".o", ".a"))]
    for source in inputs:
        if not source.is_absolute():
            source = Path(read_json(build / "link.json")["directory"]) / source
        if not source.is_file():
            raise ValueError(f"Missing current native link input: {source}")
    excluded = read_json(plugin / "excluded_objects.json")
    if any(x in link for x in excluded) or any("_author.o" in x for x in link):
        raise ValueError("Private response object in public support link")
    for tag in ["sn", "sf", "pn", "pf"]:
        if not any(x.endswith("/" + tag + "_support.o") for x in link):
            raise ValueError(f"Missing public adapter: {tag}")
    if list(package.rglob("libd52_author_contact.so")):
        raise ValueError("Private author response in public package")
    headers = list((package / "sdk/include").rglob("*"))
    for source in headers:
        if source.is_file() and source.suffix in {".h", ".inl"}:
            if "contact_models" in str(source) or any(token in source.read_text() for token in
                ["KappaBarrier(", "PT_barrier_energy(", "PH_friction_energy(", "penalty_energy("]):
                raise ValueError(f"Response implementation in public header: {source}")
    return dict(passed=True, link_inputs=len(inputs), support_sha256=expected,
                model_calls=0, gpu_allocations=0,
                scope="Current link input availability and explicit response exclusions; no new native build")


if __name__ == "__main__":
    import json

    print(json.dumps(dict(package=verify_package(), native=verify_native()), indent=2))
