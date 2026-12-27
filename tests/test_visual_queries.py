import importlib
import os
import sys
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pydantic import ValidationError

SRC = str(Path(__file__).parents[1] / "src")
ME, OTHER = "user_me", "user_other"
SAVED = {ME: ["guards"], OTHER: ["centers"]}


class _FakeResult:
    def __init__(self, rows=(), columns=()):
        self._rows, self._columns = list(rows), list(columns)

    def fetchall(self):
        return self._rows

    def keys(self):
        return self._columns

    def scalar(self):
        return len(self._rows)


class _FakeDatabase:
    """Records each statement with the connection it ran on."""

    def __init__(self):
        self.statements = []
        self.columns = ["name"]

    @contextmanager
    def session_scope(self, which="user"):
        def execute(statement, params=None):
            sql = str(statement)
            self.statements.append((which, sql))
            if sql.startswith("SELECT table_name FROM sqlmate.user_tables"):
                return _FakeResult([(name,) for name in SAVED[params["clerk_user_id"]]])
            if sql.startswith("SELECT table_name, created_at FROM sqlmate.user_tables"):
                return _FakeResult([(name, "2026-12-25 09:19:00") for name in SAVED[params["clerk_user_id"]]])
            if sql.startswith("SELECT COUNT(*) FROM sqlmate.user_tables"):
                return _FakeResult()
            return _FakeResult([("Victor Wembanyama",)], self.columns)

        yield SimpleNamespace(execute=execute)


class _FakeMetadata:
    def __init__(self):
        self.added = []

    def get_type(self, table_name, column_name):
        return "STR" if column_name == "name" else "INT"

    def add_table(self, table_name):
        self.added.append(table_name)

    def saved_columns(self, table_names):
        return {
            table: [{"column": "player_id", "data_type": "integer"}, {"column": "name", "data_type": "character varying"}]
            for table in table_names
        }


def _load(database, metadata):
    """The routers, on a fake database and with the environment of a deployment."""
    db = types.ModuleType("sqlmate.backend.utils.db")
    db.session_scope = database.session_scope
    db.get_timestamp = lambda: "2026-12-23 12:00:00"
    metadata_module = types.ModuleType("sqlmate.backend.classes.metadata")
    metadata_module.metadata = metadata
    environment = {
        "DB_TYPE": "postgresql",
        "SQLMATE_ALLOWED_SCHEMAS": "nba,stats_s2",
        "SQLMATE_BLOCKED_TABLES": "drafts",
    }
    fakes = {db.__name__: db, metadata_module.__name__: metadata_module}
    with patch.dict(os.environ, environment), patch.dict(sys.modules, fakes), patch.object(sys, "path", [SRC, *sys.path]):
        for name in [n for n in sys.modules if n.startswith("sqlmate.") and n not in fakes]:
            del sys.modules[name]
        return (
            importlib.import_module("sqlmate.backend.routers.query"),
            importlib.import_module("sqlmate.backend.routers.user_data"),
        )


def _players(table="nba.players", **fields):
    return {"table": table, "attributes": [{"attribute": "name", "alias": ""}], **fields}


class VisualQueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database, cls.metadata = _FakeDatabase(), _FakeMetadata()
        cls.query, cls.user_data = _load(cls.database, cls.metadata)
        cls.query.verify_clerk_token = lambda credentials: {"clerk_user_id": credentials}

    def setUp(self):
        self.database.statements.clear()
        self.metadata.added.clear()

    def run_query(self, *query_params, user=None, **options):
        response = SimpleNamespace(status_code=200)
        request = self.query.QueryRequest(query_params=list(query_params), options=options)
        answer = self.query.run_query(request, response, user)
        return response.status_code, answer

    def save(self, user=ME, **body):
        response = SimpleNamespace(status_code=201)
        answer = self.user_data.save_table(
            self.user_data.SaveTableRequest(**body), response, {"clerk_user_id": user}
        )
        return response.status_code, answer

    def test_a_query_reads_on_the_query_connection(self):
        status, answer = self.run_query(
            _players(
                group_by=["name"],
                aggregations=[{"attribute": "id", "type": "count"}],
                constraints=[{"attribute": "name", "operator": "PREFIX", "value": "O'N"}],
            ),
            order_by=[{"table_name": "nba.players", "attribute": "name", "sort": "desc"}],
        )

        self.assertEqual(status, 200)
        self.assertEqual(answer.table.rows, [["Victor Wembanyama"]])
        [(connection, sql)] = self.database.statements
        self.assertEqual(connection, "user")
        self.assertIn("LIKE 'O''N%'", sql)
        self.assertIn("ORDER BY name DESC", sql)

    def test_an_aggregate_is_written_in_capitals(self):
        _, answer = self.run_query(_players(aggregations=[{"attribute": "name", "type": "count"}]))

        self.assertIn("SELECT COUNT(nba.players.name) AS COUNT_name\n", answer.table.query)

    def test_no_two_columns_of_a_result_share_a_name(self):
        table = f"u_{ME}_guards"
        by_fpts = {"order_by": [{"table_name": table, "attribute": "fpts", "sort": "DESC"}]}
        attributes = [{"attribute": "fpts"}, {"attribute": "avg_fpts"}, {"attribute": "name", "alias": "Avg_FPTS_2"}]
        _, answer = self.run_query(
            _players(table, attributes=attributes, aggregations=[{"attribute": "fpts", "type": "AVG"}]), user=ME, **by_fpts
        )

        self.assertIn(
            f"SELECT AVG({table}.fpts) AS AVG_fpts_3,{table}.avg_fpts AS avg_fpts,{table}.name AS Avg_FPTS_2\n",
            answer.table.query,
        )
        self.assertIn("ORDER BY AVG_fpts_3 DESC", answer.table.query)

    def test_names_that_postgres_would_cut_to_the_same_one_stay_apart(self):
        long = "a" * 63
        _, answer = self.run_query(_players(attributes=[{"attribute": f"{long}1"}, {"attribute": f"{long}2"}]))

        self.assertIn(f"nba.players.{long}2 AS {long[:61]}_2\n", answer.table.query)

    def test_a_column_that_is_not_selected_is_sorted_by_as_the_tables_own(self):
        by_average = {"order_by": [{"table_name": "nba.players", "attribute": "avg_fpts", "sort": "ASC"}]}
        averages = _players(
            attributes=[{"attribute": "fpts"}],
            group_by=["avg_fpts"],
            aggregations=[{"attribute": "fpts", "type": "AVG"}],
        )
        _, plain = self.run_query(averages, **by_average)
        _, filtered = self.run_query(
            {**averages, "constraints": [{"attribute": "fpts", "operator": ">", "value": "1"}]}, **by_average
        )

        self.assertIn("ORDER BY nba.players.avg_fpts ASC", plain.table.query)
        self.assertIn("ORDER BY cte_nba_players.avg_fpts ASC", filtered.table.query)

    def test_with_no_table_it_sorts_by_a_column_of_the_result(self):
        _, answer = self.run_query(
            _players(attributes=[{"attribute": "name", "alias": "who"}]), order_by=[{"attribute": "who", "sort": "ASC"}]
        )

        self.assertIn("ORDER BY who ASC", answer.table.query)

    def test_only_tables_of_the_exposed_schemas_can_be_named(self):
        for table in (
            "", "players", "usr.teams", "sqlmate.anything", "SQLMATE.anything",
            "pg_tables", "pg_catalog.pg_tables", "information_schema.tables", "nba.players.name",
            "nba.players p", "nba.drafts", "nba.DRAFTS", "nba.players\n",
        ):
            with self.subTest(table=table):
                status, _ = self.run_query(_players(table))
                self.assertEqual(status, 400)
        self.assertEqual(self.database.statements, [])

    def test_every_other_field_has_to_be_a_plain_name(self):
        by = {"table_name": "nba.players", "sort": "ASC"}
        for label, query_params, options in (
            ("column", {"attributes": [{"attribute": "two words"}]}, {}),
            ("alias", {"attributes": [{"attribute": "name", "alias": "two words"}]}, {}),
            ("aggregate", {"aggregations": [{"attribute": "name", "type": "two words"}]}, {}),
            ("aggregated column", {"aggregations": [{"attribute": "two words", "type": "MAX"}]}, {}),
            ("group by", {"group_by": ["two words"]}, {}),
            ("order by", {}, {"order_by": [{**by, "attribute": "two words"}]}),
        ):
            with self.subTest(label):
                status, _ = self.run_query({**_players(), **query_params}, **options)
                self.assertEqual(status, 400)
        self.assertEqual(self.database.statements, [])

    def test_a_part_that_leaves_out_what_it_is_of_is_no_request(self):
        for label, query_params, options in (
            ("order by nothing", {}, {"order_by": [{"table_name": "nba.players", "sort": "ASC"}]}),
            ("order by, no direction", {}, {"order_by": [{"attribute": "name"}]}),
            ("order by with more to it", {}, {"order_by": [{"attribute": "name", "sort": "ASC", "nulls": "LAST"}]}),
            ("an option that isn't one", {}, {"limti": 5}),
            ("a filter on nothing", {"constraints": [{"operator": "=", "value": "5"}]}, {}),
            ("a column with more to it", {"attributes": [{"attribute": "name", "as": "who"}]}, {}),
        ):
            with self.subTest(label), self.assertRaises(ValidationError):
                self.run_query({**_players(), **query_params}, **options)
        self.assertEqual(self.database.statements, [])

    def test_a_write_keyword_is_refused(self):
        status, _ = self.run_query(
            _players(constraints=[{"attribute": "name", "operator": "=", "value": "drop"}])
        )

        self.assertEqual(status, 403)
        self.assertEqual(self.database.statements, [])

    def test_a_saved_table_can_be_queried_by_its_owner(self):
        table = f"u_{ME}_guards"
        status, _ = self.run_query(_players(table), user=ME)

        self.assertEqual(status, 200)
        self.assertEqual(self.metadata.added, [table])
        self.assertEqual(self.database.statements[1], ("sqlmate", "SET TRANSACTION READ ONLY"))
        connection, sql = self.database.statements[2]
        self.assertEqual(connection, "sqlmate")
        self.assertIn(f"FROM {table}\n", sql)

    def test_a_saved_table_is_its_owners_alone(self):
        table = f"u_{ME}_guards"
        self.assertEqual(self.run_query(_players(table))[0], 401)
        self.assertEqual(self.run_query(_players(table), user=OTHER)[0], 400)
        self.assertEqual(self.save(OTHER, table_name="copy", query_params=[_players(table)])[0], 400)

        self.assertFalse([sql for _, sql in self.database.statements if table in sql])

    def test_saving_runs_the_visual_query(self):
        status, _ = self.save(table_name="tall", query_params=[_players()], options={"limit": 5})

        self.assertEqual(status, 201)
        create = next(sql for _, sql in self.database.statements if sql.startswith("CREATE TABLE"))
        self.assertEqual(
            create.split("\n"),
            [f"CREATE TABLE sqlmate.u_{ME}_tall AS SELECT nba.players.name AS name", "FROM nba.players", "LIMIT 5", ""],
        )

    def test_saving_needs_a_visual_query_and_a_plain_name(self):
        for body in (
            {"table_name": "tall", "query": "SELECT 1"},
            {"table_name": "", "query_params": [_players()]},
            {"table_name": "two words", "query_params": [_players()]},
            {"table_name": "tall", "query_params": [_players("usr.teams")]},
        ):
            with self.subTest(body=body):
                self.assertEqual(self.save(**body)[0], 400)
        self.assertEqual(self.database.statements, [])

    def test_the_list_says_how_to_query_each_saved_table(self):
        answer = self.user_data.get_tables(SimpleNamespace(status_code=200), {"clerk_user_id": ME})

        self.assertEqual([table.model_dump(mode="json") for table in answer.tables], [{
            "table_name": "guards",
            "created_at": "2026-12-25T09:19:00Z",
            "table": f"u_{ME}_guards",
            "columns": [{"name": "player_id", "type": "INT"}, {"name": "name", "type": "VARCHAR(255)"}],
        }])

    def test_a_saved_table_with_no_time_is_listed_too(self):
        untimed = {"table_name": "guards", "created_at": None, "table": f"u_{ME}_guards", "columns": []}
        with patch.object(self.user_data, "list_user_tables", return_value=[untimed]):
            answer = self.user_data.get_tables(SimpleNamespace(status_code=200), {"clerk_user_id": ME})

        self.assertEqual([table.model_dump() for table in answer.tables], [untimed])

    def test_a_result_keeps_its_column_names(self):
        self.database.columns = ["player_id"]
        self.addCleanup(setattr, self.database, "columns", ["name"])
        response = SimpleNamespace(status_code=200)

        _, queried = self.run_query(_players())
        opened = self.user_data.get_table_data("guards", response, {"clerk_user_id": ME})

        self.assertEqual(queried.table.columns, ["player_id"])
        self.assertEqual(opened.table.columns, ["player_id"])

    def test_opening_a_saved_table_needs_a_plain_name(self):
        response = SimpleNamespace(status_code=200)
        self.user_data.get_table_data("two words", response, {"clerk_user_id": ME})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.database.statements, [])

    def test_deleting_skips_what_is_not_a_plain_name(self):
        request = self.user_data.DeleteTableRequest(table_names=["guards", "two words"])
        answer = self.user_data.drop_table(request, SimpleNamespace(status_code=200), {"clerk_user_id": ME})

        self.assertEqual(answer.deleted_tables, ["guards"])
        dropped = [sql for _, sql in self.database.statements if sql.startswith("DROP")]
        self.assertEqual(dropped, [f"DROP TABLE IF EXISTS sqlmate.u_{ME}_guards"])


if __name__ == "__main__":
    unittest.main()
