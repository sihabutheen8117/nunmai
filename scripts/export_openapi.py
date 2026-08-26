"""Export the deterministic OpenAPI contract from the FastAPI application."""

import json
from pathlib import Path

from nunmai_api.main import app


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    output = root / "contracts" / "openapi" / "nunmai-control-plane-v1.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(output)


if __name__ == "__main__":
    main()

