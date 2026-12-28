import asyncio
import json
import os
from contextlib import asynccontextmanager

import metrics_client
import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from metrics_client.asgi import Timed

from sqlmate.backend.utils.constants import METRICS_TOKEN, METRICS_URL, PORT, SQLMATE_SCHEMA_DIR
from sqlmate.backend.classes.http import SchemaTable
from sqlmate.backend.routers import user_data, query
from sqlmate.backend.startup import run_startup


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    run_startup()
    metrics_client.start("sqlmate", url=METRICS_URL, token=METRICS_TOKEN)
    yield
    await asyncio.to_thread(metrics_client.stop, 5)     # what is still queued goes out now


app = FastAPI(
    title="SQLMate API",
    description="Visual queries over a database, and the results that a user saves",
    lifespan=lifespan,
    # The names in the type registry (scripts/export_contract.py): each route is called what its function is
    generate_unique_id_function=lambda route: route.name,
)
app.add_middleware(Timed)       # how long each request took: the last one added is the outermost


@app.get("/", include_in_schema=False)
def home():
    return "Welcome to SQLMate API!"


@app.get("/health", include_in_schema=False)
def health_check():
    return {"status": "healthy", "message": "SQLMate API is running"}


@app.get("/schema", response_model=list[SchemaTable])
def get_schema():
    schema_path = os.path.join(SQLMATE_SCHEMA_DIR, "db_schema.json")
    if not os.path.exists(schema_path):
        return JSONResponse(
            status_code=404,
            content={"status": "error", "message": "Schema not found. Startup may not have run yet."},
        )
    with open(schema_path, "r") as f:
        schema = json.load(f)
    return schema


app.include_router(router=user_data.router, prefix="/users")
app.include_router(router=query.router, prefix="/query")

if __name__ == "__main__":
    # We're installed as a package
    uvicorn.run("sqlmate.backend.main:app", host="::", port=PORT)
