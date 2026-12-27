from datetime import datetime, timezone
from typing import Annotated, Any, List, Literal, Optional

from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from typing_extensions import NotRequired, TypeAliasType, TypedDict

# What this API takes and answers. Its callers have their types made from here: CI holds it against the type registry,
# court-vision/typestry (scripts/export_contract.py).

StatusKind = TypeAliasType("StatusKind", Literal['success', 'error', 'warning'])

class Answer(BaseModel):
	"""Sent whole: a field with nothing in it is there too, as its default, and callers are told so."""
	model_config = ConfigDict(json_schema_serialization_defaults_required=True)

class StatusResponse(Answer):
	status: StatusKind
	message: Optional[str] = None
	code: Optional[int] = None

class Table(Answer):
	query: str = Field(description="The SQL that was run")
	created_at: Optional[str] = Field(None, description="When, in UTC")
	columns: List[str] = []
	rows: List[List[Any]] = []

# ================================= A VISUAL QUERY =================================

NO_OTHER_KEY = ConfigDict(extra="forbid")

class QueryAttribute(TypedDict):
	__pydantic_config__ = NO_OTHER_KEY
	attribute: str
	alias: NotRequired[str]

class QueryConstraint(TypedDict):
	__pydantic_config__ = NO_OTHER_KEY
	attribute: str
	operator: str
	value: str

class QueryAggregation(TypedDict):
	__pydantic_config__ = NO_OTHER_KEY
	attribute: str
	type: str

class QueryParams(BaseModel):
	"""One table of the query, and what is asked of it."""
	table: str
	attributes: List[QueryAttribute]
	constraints: Optional[List[QueryConstraint]] = None
	group_by: Optional[List[str]] = None
	aggregations: Optional[List[QueryAggregation]] = None

	def get(self, key: str, default=None) -> Any:
		"""Get a value from the query parameters."""
		return getattr(self, key, default)

class QueryOrder(TypedDict):
	__pydantic_config__ = NO_OTHER_KEY
	table_name: NotRequired[Annotated[str, Field(description="Left out, it sorts by a column of the result")]]
	attribute: str
	sort: str

class QueryOptions(TypedDict):
	__pydantic_config__ = NO_OTHER_KEY
	limit: NotRequired[Optional[int]]
	order_by: NotRequired[Optional[List[QueryOrder]]]

# ================================= WHAT CAN BE QUERIED =================================

class SchemaColumn(Answer):
	name: str
	type: str

class SchemaTable(Answer):
	"""A table that a query may read."""
	table: str
	columns: List[SchemaColumn]

# The database keeps UTC without saying so
UtcTime = Annotated[datetime, AfterValidator(lambda at: at if at.tzinfo else at.replace(tzinfo=timezone.utc))]

class UserTable(SchemaTable):
	"""A result that its owner saved, with the `table` and `columns` that a query reads it by."""
	table_name: str = Field(description="The name its owner gave it")
	created_at: Optional[UtcTime] = Field(description="When it was saved, in UTC")
