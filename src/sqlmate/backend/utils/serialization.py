from sqlmate.backend.classes.http import Table

def query_output_to_table(query_output: list[tuple], column_names: list[str], query_body: str) -> Table:
	# This is what the API client expects to be able to deserialize into the table
	return Table(
		query=query_body,
		created_at=None,  # This can be set to None as we don't have this information in the query output yet
		columns=column_names,
		rows=[list(row) for row in query_output]
	)
