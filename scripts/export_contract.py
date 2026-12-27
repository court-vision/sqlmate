"""
Writes what this API takes and answers to stdout, as OpenAPI.

    python scripts/export_contract.py > sqlmate.json

CI hands it to the type registry (court-vision/typestry), which makes the callers' types from it and refuses a change
that a page open from before it can't take (.github/workflows/contract.yml). No server and no database: the one thing that
reads the database when it is imported, the metadata of its tables, is stood in for.
"""

import json
import sys
from types import SimpleNamespace

sys.modules["sqlmate.backend.classes.metadata"] = SimpleNamespace(metadata=None)  # type: ignore[assignment]

from sqlmate.backend.main import app  # noqa: E402

json.dump(app.openapi(), sys.stdout, indent=2)
sys.stdout.write("\n")
