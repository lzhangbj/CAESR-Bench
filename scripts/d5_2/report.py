"""Read completed campaign evidence and emit a small, credential-free summary."""

# Keep direct CLI execution and package imports consistent.
if __package__ in (None, ""):
    import sys
    from pathlib import Path
    sys.path[:0] = [str(Path(__file__).resolve().parents[2]), str(Path(__file__).resolve().parents[2] / "src")]

import argparse
import json
from pathlib import Path
from scripts.d5_2.common import LATEST_PILOT, read_json, write


def summary(root):
    root = Path(root)
    development = read_json(root / "development_completion.json")
    evaluation = read_json(root / "evaluation_completion.json")
    rows = []
    for result in evaluation["results"]:
        row = {
            k: result[k]
            for k in (
                "attempt",
                "case",
                "probe",
                "valid",
                "success",
                "cleanup_confirmed",
            )
        }
        if "failure" in result:
            row["failure"] = result["failure"]
        if "metric" in result:
            metric = result["metric"]
            row.update(
                mean_mm=1000 * metric["equal_group_mean_m"],
                cloth_p95_mm=1000 * metric["cloth"]["p95_m"],
                body_p95_mm=1000 * metric["object_surface"]["p95_m"],
            )
        rows.append(row)
    attempts = [
        {
            k: r[k]
            for k in (
                "attempt",
                "backend",
                "requested_model",
                "actual_init_models",
                "status",
                "model_calls",
                "development_seconds",
                "cleanup_confirmed",
                "usage_telemetry",
            )
        }
        for r in development["attempts"]
    ]
    return dict(
        completed=read_json(root / "campaign_status.json")["status"] == "completed",
        active_seconds_per_attempt=development["active_seconds_per_attempt"],
        policy=development["policy"],
        attempts=attempts,
        evaluation=rows,
        evaluation_gates=evaluation.get("gates", []),
        rollouts=evaluation["rollouts"],
        all_cleaned=development["all_cleaned"] and evaluation["all_cleaned"],
        tokens_reported=sum(
            r["usage_telemetry"]["input_tokens"] + r["usage_telemetry"]["output_tokens"]
            for r in attempts
        ),
        cli_estimated_cost_usd=sum(
            r["usage_telemetry"]["reported_cost_usd"] for r in attempts
        ),
        interpretation="Two trials show implementation challenges; no general model difficulty ranking.",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", type=Path, default=LATEST_PILOT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = summary(args.campaign)
    if args.output:
        write(args.output, result)
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))
