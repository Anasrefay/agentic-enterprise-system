import json

from routing.supervision.cli import main
from routing.supervision.io import load_case_catalog, load_candidate_configs
from routing.supervision.types import RunObservation


def test_cli_build_and_verify(tmp_path):
    cases = load_case_catalog(case_ids=["T02", "T03", "T05"])
    configs = [
        config for config in load_candidate_configs()
        if config.config_id in {"low", "medium", "high"}
    ]
    observations = []
    for index, case in enumerate(cases):
        for config in configs:
            observations.append(RunObservation(
                case_id=case.case_id,
                config_id=config.config_id,
                status="success",
                timestamp=f"2026-12-11T00:00:0{index}+00:00",
                duration_ms=50.0,
                cost_usd=0.0,
                response="answer",
                evaluation="not_evaluated",
            ))

    raw_path = tmp_path / "raw.jsonl"
    raw_path.write_text(
        "".join(
            json.dumps(observation.to_dict(), sort_keys=True) + "\n"
            for observation in observations
        ),
        encoding="utf-8",
    )

    build_exit = main([
        "build",
        "--version", "cli-v1",
        "--observations", str(raw_path),
        "--output", str(tmp_path / "datasets"),
        "--cases", "T02,T03,T05",
        "--configs", "low,medium",
    ])

    assert build_exit == 0
    assert (tmp_path / "datasets" / "cli-v1" / "manifest.json").exists()

    verify_exit = main([
        "verify",
        "--dataset", str(tmp_path / "datasets" / "cli-v1"),
    ])

    assert verify_exit == 0

    auto_exit = main([
        "build",
        "--version", "cli-auto-v1",
        "--observations", str(raw_path),
        "--output", str(tmp_path / "datasets"),
    ])

    assert auto_exit == 0
    assert (tmp_path / "datasets" / "cli-auto-v1" / "manifest.json").exists()
