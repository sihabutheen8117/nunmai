"""Exercise a published Bento image from inside its network-disabled container."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform
import time
from urllib.error import URLError
from urllib.request import Request, urlopen


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe-path", type=Path, required=True)
    return parser.parse_args()


def _wait_until_ready() -> None:
    deadline = time.monotonic() + 60
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urlopen("http://127.0.0.1:3000/v1/readyz", timeout=1) as response:
                if response.status == 200:
                    return
        except (OSError, URLError) as exc:
            last_error = exc
        time.sleep(0.25)
    raise RuntimeError("published Bento image readiness timed out") from last_error


def main() -> None:
    probe = json.loads(_arguments().probe_path.read_text(encoding="utf-8"))
    rows = probe["rows"]
    expected = probe["expected_positive_probabilities"]
    threshold = float(probe["selected_threshold"])
    tolerance = float(probe["absolute_tolerance"])
    _wait_until_ready()
    request = Request(
        "http://127.0.0.1:3000/v1/predict",
        data=json.dumps({"rows": rows}, separators=(",", ":")).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=30) as response:
        if response.status != 200:
            raise RuntimeError("published Bento image returned a non-success status")
        predictions = json.loads(response.read())
    if not isinstance(predictions, list) or len(predictions) != len(expected):
        raise RuntimeError("published Bento image returned an invalid prediction count")
    deltas: list[float] = []
    for prediction, expected_probability in zip(predictions, expected, strict=True):
        if set(prediction) != {"positive_probability", "predicted_positive"}:
            raise RuntimeError("published Bento image changed the response signature")
        probability = float(prediction["positive_probability"])
        delta = abs(probability - float(expected_probability))
        if delta > tolerance:
            raise RuntimeError("published Bento image changed model probabilities")
        if bool(prediction["predicted_positive"]) != (probability >= threshold):
            raise RuntimeError("published Bento image changed threshold behavior")
        deltas.append(delta)
    evidence = {
        "schema_version": "1.0.0",
        "passed": True,
        "production_traffic_authorized": False,
        "network": "none",
        "python_version": platform.python_version(),
        "http_route": "/v1/predict",
        "row_count": len(predictions),
        "maximum_probability_delta": max(deltas, default=0.0),
    }
    print(json.dumps(evidence, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
