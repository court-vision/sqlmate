from sqlmate.backend.classes.metadata import metadata
from sqlmate.backend.utils.guard import (
    assert_aggregate, assert_identifier, assert_operator, assert_table, quote_literal, safe_numeric,
)
from typing import Collection, List
from sqlmate.backend.classes.http import QueryParams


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

    def get_SELECT_clause(self, num_tables: int) -> str:
        clause = ""

        for attr in self.attributes:
            # One table's columns need no table in their names; a saved table's name would not leave room for them
            parts = attr.attribute.split(".") if num_tables > 1 else [attr.attribute.split(".")[-1]]
            if agg_type := self.check_aggregation(attr.attribute):
                clause += f"{agg_type}({attr.attribute})"
                alias = attr.alias if attr.alias else "_".join([agg_type] + parts)
            else:
                clause += f"{attr.attribute}"
                alias = attr.alias if attr.alias else "_".join(parts)
            self.alias_map[attr.attribute] = alias # For use in the ORDER BY clause
            clause += f" AS {alias},"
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

