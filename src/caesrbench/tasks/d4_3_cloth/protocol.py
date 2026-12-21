"""Data-only pilot output contract, independently checked by the trusted scorer."""

from pathlib import Path
import numpy as np, zipfile, json, sys


try:
    from observable_metric import summarize as observable_summary, invalid as invalid_tail, aggregate as aggregate_tails, phase_mean, read_fraction
except ModuleNotFoundError:
    from caesrbench.tasks.d4_common.observable_metric import summarize as observable_summary, invalid as invalid_tail, aggregate as aggregate_tails, phase_mean, read_fraction

TIMES = np.arange(201) * 0.04


def load_prediction(path):
    p = Path(path)
    if p.is_symlink() or not p.is_file() or p.stat().st_size > 8 * 1024**2:
        raise ValueError("Nonregular or oversized prediction")
    with zipfile.ZipFile(p) as z:
        expected = {"times_s.npy": (201,), "positions.npy": (201, 289, 3)}
        if (
            len(z.infolist()) != 2
            or set(z.namelist()) != set(expected)
            or sum(i.file_size for i in z.infolist()) > 8 * 1024**2
        ):
            raise ValueError("Invalid NPZ expansion")
        # Reject hostile allocation dimensions before NumPy materializes any array.
        for name, shape in expected.items():
            with z.open(name) as stream:
                version = np.lib.format.read_magic(stream)
                if version == (1, 0):
                    actual, order, dtype = np.lib.format.read_array_header_1_0(stream)
                elif version == (2, 0):
                    actual, order, dtype = np.lib.format.read_array_header_2_0(stream)
                else:
                    raise ValueError("Unsupported NPY header")
                if actual != shape or dtype.kind not in "fiu" or dtype.hasobject:
                    raise ValueError("Invalid array header")
                if (
                    stream.tell() + int(np.prod(shape)) * dtype.itemsize
                    != z.getinfo(name).file_size
                ):
                    raise ValueError("Array byte length mismatch")
    with np.load(p, allow_pickle=False) as z:
        if set(z.files) != {"times_s", "positions"}:
            raise ValueError("Output keys must be times_s and positions")
        t = z["times_s"]
        x = z["positions"]
        if t.dtype.kind not in "fiu" or x.dtype.kind not in "fiu":
            raise ValueError("Numeric arrays required")
        if t.shape != (201,) or x.shape != (201, 289, 3):
            raise ValueError("Incorrect output shape")
        if (
            not np.isfinite(t).all()
            or not np.isfinite(x).all()
            or not np.allclose(t, TIMES, atol=1e-8, rtol=0)
        ):
            raise ValueError("Invalid times or nonfinite states")
        if np.max(np.abs(x.astype(np.float64))) > 100:
            raise ValueError("World guard exceeded")
        return x.astype(np.float64)


def metrics(pred, truth, *, tail_fraction=.25):
    d = np.linalg.norm(pred - truth, axis=-1)
    e, phases = phase_mean(d, np.where(TIMES < 1, 0, np.where(TIMES < 6, 1, 2)))
    legacy = 100 / (1 + (e / 0.02) ** 2)
    return dict(
        **observable_summary(e, .02, tail_fraction),
        phase_errors_m=phases.tolist(),
        legacy_tail_25=float(np.sort(legacy)[:73].mean()),
        mean_error_m=float(e.mean()),
        p99_error_m=float(np.quantile(d, 0.99)),
        max_error_m=float(d.max()),
    )


if __name__ == "__main__":
    load_prediction(sys.argv[1])
    print(
        json.dumps(
            dict(valid=True, frames=201, points=289, correctness_evaluated=False)
        )
    )
