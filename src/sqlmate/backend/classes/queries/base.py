from sqlmate.backend.classes.metadata import metadata
from sqlmate.backend.utils.guard import (
    assert_aggregate, assert_identifier, assert_operator, assert_table, quote_literal, safe_numeric,
)
from typing import Collection, List
from sqlmate.backend.classes.http import QueryParams

_NAME_LENGTH = 63  # the most PostgreSQL keeps of a name


# Class that will be used to initialize a TableQuery object
# which we will use to generate the query
class BaseQuery:
    def __init__(self, input: QueryParams, saved_tables: Collection[str] = ()) -> None:
        self.table_name: str = assert_table(input.get("table", ""), saved_tables)
        if not input.get("attributes"):
            raise ValueError(f"No attributes selected for {self.table_name} table")
        self.attributes: List[Attribute] = [Attribute(details, self.table_name) for details in (input.get("attributes") or [])]
        self.constraints: List[Constraint] = [Constraint(details, self.table_name) for details in (input.get("constraints") or [])]
        self.group_by: List[str] = [f"{self.table_name}.{assert_identifier(attribute, 'group by column')}" for attribute in (input.get("group_by") or [])]
        self.aggregations: List[Aggregation] = [Aggregation(details, self.table_name) for details in (input.get("aggregations") or [])]

        self.alias_map: dict = {}

    # name_outputs has to have named the columns first
    def get_SELECT_clause(self) -> str:
        clause = ""

        for attr in self.attributes:
            if agg_type := self.check_aggregation(attr.attribute):
                clause += f"{agg_type}({attr.attribute})"
            else:
                clause += f"{attr.attribute}"
            clause += f" AS {attr.alias},"
        clause = clause[:-1]

        return clause

    def get_WHERE_clause(self) -> str:
        clause = ""
        for constraint in self.constraints:
            clause += f"{constraint.attribute} {constraint.operator} {constraint.value} AND "

        return clause
    
    def get_GROUP_BY_clause(self) -> str:
        clause = ','.join(self.group_by)

        return clause
    
    # Returns the aggregation type of the column
    def check_aggregation(self, attr_name: str) -> str:
        for agg in self.aggregations:
            if agg.attribute == attr_name:
                return agg.type
        return ""

class Attribute:
    def __init__(self, input: dict, table_name: str) -> None:
        column = assert_identifier(input.get("attribute", ""), "attribute")
        self.attribute: str = f"{table_name}.{column}"
        alias = input.get("alias", "")
        self.alias: str = assert_identifier(alias, "alias") if alias else ""


class Constraint:
    def __init__(self, input: dict, table_name: str) -> None:
        column = assert_identifier(input.get("attribute", ""), "attribute")
        self.attribute: str = f"{table_name}.{column}"
        self.operator: str = assert_operator(input.get("operator", ""))
        self.value: str = self.process_value(input.get("value", ""))

    # Handles if we are comparing strings
    def process_value(self, value: str) -> str:
        # Use rsplit to handle schema-qualified names like "nba.players.name"
        table_name, attribute_name = self.attribute.rsplit(".", 1)
        db_type = metadata.get_type(table_name, attribute_name)
        if db_type in ["STR", "DATE"]:
            # quote_literal escapes the value; the % wildcards are ours, added
            # outside the escaped text so a value containing a quote cannot
            # terminate the literal early.
            if self.operator in ["=", "!=", ">=", "<="]:
                new_value = quote_literal(value)
            else:
                if self.operator == "SUBSTRING":
                    new_value = quote_literal(f"%{value}%")
                elif self.operator == "PREFIX":
                    new_value = quote_literal(f"{value}%")
                elif self.operator == "SUFFIX":
                    new_value = quote_literal(f"%{value}")
                else:
                    new_value = quote_literal(value)
                self.operator = "LIKE"
        else:
            new_value = safe_numeric(value)

        return new_value


class Aggregation:
    def __init__(self, input: dict, table_name: str) -> None:
        column = assert_identifier(input.get("attribute", ""), "aggregated column")
        self.attribute: str = f"{table_name}.{column}"
        self.type: str = assert_aggregate(input.get("type", ""))


def name_outputs(queries: List[BaseQuery]) -> None:
    """Name every selected column that the client gave no alias, so that no two in the result are alike.

    A plain column keeps its own name wherever it can, so an aggregate is the one that makes way.
    """
    outputs = [(query, attr, query.check_aggregation(attr.attribute)) for query in queries for attr in query.attributes]
    taken = {_stored_name(attr.alias) for _, attr, _ in outputs if attr.alias}
    for query, attr, agg_type in sorted(outputs, key=lambda output: bool(output[2])):
        if not attr.alias:
            # One table's columns need no table in their names; a saved table's name would not leave room for them
            parts = attr.attribute.split(".") if len(queries) > 1 else [attr.attribute.split(".")[-1]]
            attr.alias = _free_name("_".join([agg_type] + parts if agg_type else parts), taken)
        query.alias_map[attr.attribute] = attr.alias  # For use in the ORDER BY clause


def _stored_name(name: str) -> str:
    """How PostgreSQL stores a name written without quotes, so two names that are alike to it are equal here."""
    return name.lower()[:_NAME_LENGTH]


def _free_name(name: str, taken: set[str]) -> str:
    """`name`, or with a number after it if `taken` has it already. Adds it to `taken`."""
    free, number = name, 2
    while _stored_name(free) in taken:
        suffix = f"_{number}"
        free = name[:_NAME_LENGTH - len(suffix)] + suffix
        number += 1
    taken.add(_stored_name(free))
    return free
