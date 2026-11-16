"""Write the OpenAPI schema to backend/openapi.json.

The frontend generates its API types from this file: run `make openapi` after
changing any endpoint or schema, and commit the result.
"""

import json
from pathlib import Path

from syna.main import app

OUTPUT = Path(__file__).resolve().parents[1] / "openapi.json"


def main() -> None:
    OUTPUT.write_text(json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n")
    print(f"Wrote {OUTPUT}")


if __name__ == "__main__":
    main()
