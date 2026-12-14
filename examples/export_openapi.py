"""Export the API contract without starting the app or connecting to services."""

import json
from pathlib import Path

from ai_platform_api.api import app


def main() -> None:
    destination = Path(__file__).resolve().parents[1] / "docs/openapi.json"
    destination.write_text(json.dumps(app.openapi(), indent=2) + "\n")
    print(destination)


if __name__ == "__main__":
    main()
