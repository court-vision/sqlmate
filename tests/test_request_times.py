import sys
import unittest
from types import SimpleNamespace

from fastapi.testclient import TestClient
from metrics_client import recording

# The one module that reads the database when it is imported, stood in for as scripts/export_contract.py does
sys.modules.setdefault("sqlmate.backend.classes.metadata", SimpleNamespace(metadata=None))

from sqlmate.backend.main import app  # noqa: E402


class RequestTimes(unittest.TestCase):
    def test_a_request_is_one_point_and_holds_nothing_that_was_asked(self):
        client = TestClient(app, raise_server_exceptions=False)     # not entered, so nothing starts and no database is read
        with recording() as points:
            client.get("/health")
            client.get("/")
            client.post("/query", json={"query_params": "players.name"})
            client.get("/users/none_such")
        self.assertEqual(
            [{name: value for name, value in point.items() if name not in ("id", "at", "value")} for point in points],
            [{"metric": "api.request", "subject": "POST /query", "outcome": "refused", "labels": {"status": "422"}, "why": "answered 422"}],
        )


if __name__ == "__main__":
    unittest.main()
