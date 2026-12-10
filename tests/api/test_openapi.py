"""`python -m layover.api.openapi` writes the document the web app generates its types from."""

import json
import os
import subprocess
import sys
from pathlib import Path

from layover.api.openapi import main


def test_main_writes_the_openapi_document(tmp_path: Path) -> None:
    target = tmp_path / "openapi.json"

    main([str(target)])

    text = target.read_text(encoding="utf-8")
    assert text.endswith("}\n")
    document = json.loads(text)
    assert "ConversationView" in document["components"]["schemas"]
    assert list(document["components"]["schemas"]) == sorted(document["components"]["schemas"])


def test_the_module_runs_without_a_database(tmp_path: Path) -> None:
    target = tmp_path / "openapi.json"
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}

    result = subprocess.run(
        [sys.executable, "-m", "layover.api.openapi", str(target)],
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    document = json.loads(target.read_text(encoding="utf-8"))
    assert "ConversationView" in document["components"]["schemas"]


def test_the_steps_are_a_union_discriminated_by_kind(tmp_path: Path) -> None:
    target = tmp_path / "openapi.json"

    main([str(target)])

    document = json.loads(target.read_text(encoding="utf-8"))
    items = document["components"]["schemas"]["ConversationView"]["properties"]["steps"]["items"]
    assert items["discriminator"]["propertyName"] == "kind"
    assert set(items["discriminator"]["mapping"]) == {
        "model",
        "tool",
        "policy",
        "approval",
        "refund",
    }
    assert len(items["oneOf"]) == 5
