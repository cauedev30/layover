"""Writes the API's OpenAPI document to a file: `python -m layover.api.openapi web/openapi.json`.

The web app generates its TypeScript types from that file, so CI can check the types without a
running server. Building the app does not open the database (the service is built in the
lifespan, which does not run here), so this needs no `DATABASE_URL`.
"""

import json
import sys
from collections.abc import Sequence
from pathlib import Path

from layover.api.app import create_app
from layover.config import get_settings


def main(argv: Sequence[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        raise SystemExit("usage: python -m layover.api.openapi <path>")
    document = create_app(get_settings()).openapi()
    text = json.dumps(document, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    Path(args[0]).write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
