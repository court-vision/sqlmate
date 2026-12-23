from sqlalchemy import text
from sqlmate.backend.utils.clerk_auth import optional_security, verify_clerk_token
from sqlmate.backend.utils.serialization import query_output_to_table
from sqlmate.backend.utils.generators import compile_query
from sqlmate.backend.utils.guard import NotReadOnly
from sqlmate.backend.utils.db import get_timestamp, session_scope
from sqlmate.backend.utils.user_tables import own_saved_tables, saved_tables_named
from sqlmate.backend.classes.http import StatusResponse, Table, QueryParams

from sqlalchemy.exc import SQLAlchemyError
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, status, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel

router = APIRouter()


# ================================= QUERY ENDPOINTS =================================

class QueryRequest(BaseModel):
	query_params: List[QueryParams]
	options: Optional[Dict[str, Any]] = None
class QueryResponse(BaseModel):
	status: StatusResponse
	table: Table | None = None
@router.post("", response_model=QueryResponse, status_code=status.HTTP_200_OK)
def run_query(
	req: QueryRequest,
	response: Response,
	credentials: Optional[HTTPAuthorizationCredentials] = Depends(optional_security),
) -> QueryResponse:
	# Signed-out callers are welcome, except to saved tables: those are their owner's
	saved = saved_tables_named(req.query_params)
	if saved:
		if credentials is None:
			response.status_code = status.HTTP_401_UNAUTHORIZED
			return QueryResponse(
				status=StatusResponse(
					status="error",
					message="Sign in to query a saved table"
				),
				table=None
			)
		saved = own_saved_tables(saved, verify_clerk_token(credentials)["clerk_user_id"])

	# Validate the input data and write the SQL
	try:
		query_body = compile_query(req.query_params, req.options, saved)
	except ValueError as e:
		print(e)
		response.status_code = status.HTTP_403_FORBIDDEN if isinstance(e, NotReadOnly) else status.HTTP_400_BAD_REQUEST
		return QueryResponse(
			status=StatusResponse(
				status="error",
				message=str(e)
			),
			table=None
		)

	try:
		# Only the role that keeps the saved tables can read them.
		with session_scope("sqlmate" if saved else "user") as session:
			if saved:
				session.execute(text("SET TRANSACTION READ ONLY"))
			result = session.execute(text(query_body))
			if result is None:
				# If there are no results, return an error
				print("No data found")
				response.status_code = status.HTTP_404_NOT_FOUND
				return QueryResponse(
					status=StatusResponse(
						status="error",
						message="No data found"
					),
					table=None
				)
			column_names = list(result.keys())
			rows: Any = result.fetchall()
	except SQLAlchemyError as e:
		print(e)
		response.status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
		return QueryResponse(
			status=StatusResponse(
				status="error",
				message="Failed to execute query"
			),
			table=None
		)

	table: Table = query_output_to_table(rows, column_names, query_body, len(req.query_params))
	table.created_at = get_timestamp()
	return QueryResponse(
		status=StatusResponse(
			status="success",
			message="Query executed successfully"
		),
		table=table
	)
