"""FastAPI entry point for the local experiment dashboard and controls."""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi import Path as PathParam
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from evoagent.api.control_service import DashboardControlService
from evoagent.api.exports import render_task_csv
from evoagent.api.read_service import DashboardError, DashboardReadService
from evoagent.api.schemas import (
    CandidateListResponse,
    ComparisonRequest,
    ComparisonResponse,
    DatasetRegistryResponse,
    EmptyRunRequest,
    EnqueueRunResponse,
    ErrorDetail,
    ErrorEnvelope,
    EventListResponse,
    ExperimentCreatedResponse,
    ExperimentCreateRequest,
    ExperimentDetail,
    ExperimentListResponse,
    GenerationListResponse,
    JobView,
    RunSummaryResponse,
    StrategyRegistryResponse,
    TaskListResponse,
)
from evoagent.core.contracts import EvaluationRole, StrategyId
from evoagent.core.engine_contracts import EvolutionState
from evoagent.storage.sqlite_store import SQLiteStore, StoreIntegrityError

API_PREFIX = "/api/v1"
DEFAULT_DATABASE = Path(".evoagent/evoagent.sqlite3")
_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"
_EMPTY_RUN_BODY_OPENAPI = {
    "requestBody": {
        "required": False,
        "content": {
            "application/json": {
                "schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "maxProperties": 0,
                }
            }
        },
    }
}


def create_app(database: str | Path | None = None) -> FastAPI:
    database_path = Path(
        database or os.environ.get("EVOAGENT_DB", str(DEFAULT_DATABASE))
    ).expanduser()

    app = FastAPI(title="EvoAgent Local API", version="1.0.0")
    app.state.database_path = database_path
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Idempotency-Key"],
        allow_credentials=False,
    )

    @app.middleware("http")
    async def add_request_id(
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        request_id = uuid.uuid4().hex
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response

    @app.exception_handler(DashboardError)
    async def dashboard_error_handler(request: Request, exc: DashboardError) -> JSONResponse:
        return _error_response(
            request,
            exc.status_code,
            exc.code,
            str(exc),
            exc.details,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        errors = [
            {"location": list(error["loc"]), "message": error["msg"], "type": error["type"]}
            for error in exc.errors()
        ]
        return _error_response(
            request,
            422,
            "VALIDATION_ERROR",
            "request parameters failed validation",
            {"errors": errors},
        )

    @app.exception_handler(StoreIntegrityError)
    async def integrity_error_handler(request: Request, exc: StoreIntegrityError) -> JSONResponse:
        return _error_response(
            request,
            500,
            "PERSISTED_DATA_INTEGRITY_ERROR",
            "persisted experiment data failed integrity validation",
            {},
        )

    def store_dependency() -> Iterator[SQLiteStore]:
        with SQLiteStore(database_path) as store:
            yield store

    @app.get(f"{API_PREFIX}/strategies", response_model=StrategyRegistryResponse)
    def list_strategies(
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
    ) -> StrategyRegistryResponse:
        return DashboardControlService(store).strategies()

    @app.get(f"{API_PREFIX}/datasets", response_model=DatasetRegistryResponse)
    def list_datasets(
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
    ) -> DatasetRegistryResponse:
        return DashboardControlService(store).datasets()

    @app.post(
        f"{API_PREFIX}/experiments",
        response_model=ExperimentCreatedResponse,
        status_code=201,
    )
    def create_experiment(
        body: ExperimentCreateRequest,
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
    ) -> ExperimentCreatedResponse:
        return DashboardControlService(store).create_experiment(body)

    @app.get(f"{API_PREFIX}/health")
    def health(
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
    ) -> dict[str, object]:
        return {
            "data": {
                "api": "ok",
                "database": "ok",
                "worker": _worker_health(store),
            }
        }

    @app.get(f"{API_PREFIX}/experiments", response_model=ExperimentListResponse)
    def list_experiments(
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(ge=1, le=100)] = 25,
        strategy: Annotated[StrategyId | None, Query()] = None,
        status: Annotated[EvolutionState | None, Query()] = None,
        dataset_id: Annotated[str | None, Query(min_length=1, max_length=96)] = None,
        search: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    ) -> ExperimentListResponse:
        items, total = DashboardReadService(store).list_experiments(
            page=page,
            page_size=page_size,
            strategy=strategy,
            status=status,
            dataset_id=dataset_id,
            search=search,
        )
        return ExperimentListResponse(
            data=items,
            page=page,
            page_size=page_size,
            total=total,
        )

    @app.get(
        f"{API_PREFIX}/experiments/{{experiment_id}}",
        response_model=ExperimentDetail,
    )
    def get_experiment(
        experiment_id: Annotated[
            str, PathParam(min_length=1, max_length=96, pattern=_ID_PATTERN)
        ],
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
    ) -> ExperimentDetail:
        return DashboardReadService(store).experiment_detail(experiment_id)

    @app.get(f"{API_PREFIX}/runs/{{run_id}}", response_model=RunSummaryResponse)
    def get_run(
        run_id: Annotated[str, PathParam(min_length=1, max_length=96, pattern=_ID_PATTERN)],
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
    ) -> RunSummaryResponse:
        return RunSummaryResponse(data=DashboardReadService(store).run_summary(run_id))

    @app.get(f"{API_PREFIX}/runs/{{run_id}}/generations", response_model=GenerationListResponse)
    def get_generations(
        run_id: Annotated[str, PathParam(min_length=1, max_length=96, pattern=_ID_PATTERN)],
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
    ) -> GenerationListResponse:
        return GenerationListResponse(data=DashboardReadService(store).generations(run_id))

    @app.get(f"{API_PREFIX}/runs/{{run_id}}/candidates", response_model=CandidateListResponse)
    def get_candidates(
        run_id: Annotated[str, PathParam(min_length=1, max_length=96, pattern=_ID_PATTERN)],
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
    ) -> CandidateListResponse:
        return CandidateListResponse(data=DashboardReadService(store).candidates(run_id))

    @app.get(f"{API_PREFIX}/runs/{{run_id}}/tasks", response_model=TaskListResponse)
    def get_tasks(
        run_id: Annotated[str, PathParam(min_length=1, max_length=96, pattern=_ID_PATTERN)],
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
        page: Annotated[int, Query(ge=1)] = 1,
        page_size: Annotated[int, Query(ge=1, le=500)] = 100,
        role: Annotated[EvaluationRole | None, Query()] = None,
    ) -> TaskListResponse:
        service = DashboardReadService(store)
        rows = service.task_outcomes(run_id, role=role)
        start = (page - 1) * page_size
        return TaskListResponse(
            data=rows[start : start + page_size],
            page=page,
            page_size=page_size,
            total=len(rows),
        )

    @app.get(f"{API_PREFIX}/runs/{{run_id}}/events", response_model=EventListResponse)
    def get_events(
        run_id: Annotated[str, PathParam(min_length=1, max_length=96, pattern=_ID_PATTERN)],
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
    ) -> EventListResponse:
        return EventListResponse(data=DashboardReadService(store).events(run_id))

    @app.get(f"{API_PREFIX}/jobs/{{job_id}}", response_model=JobView)
    def get_job(
        job_id: Annotated[str, PathParam(min_length=1, max_length=96, pattern=_ID_PATTERN)],
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
    ) -> JobView:
        return DashboardReadService(store).job(job_id)

    @app.post(
        f"{API_PREFIX}/experiments/{{experiment_id}}/runs",
        response_model=EnqueueRunResponse,
        status_code=202,
        openapi_extra=_EMPTY_RUN_BODY_OPENAPI,
    )
    async def enqueue_run(
        experiment_id: Annotated[
            str, PathParam(min_length=1, max_length=96, pattern=_ID_PATTERN)
        ],
        idempotency_key: Annotated[
            str, Header(alias="Idempotency-Key", min_length=1, max_length=128)
        ],
        request: Request,
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
    ) -> EnqueueRunResponse:
        await _validate_empty_run_body(request)
        return DashboardControlService(store).enqueue_run(experiment_id, idempotency_key)

    @app.post(f"{API_PREFIX}/runs/{{run_id}}/cancel", response_model=JobView)
    def cancel_run(
        run_id: Annotated[str, PathParam(min_length=1, max_length=96, pattern=_ID_PATTERN)],
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
    ) -> JobView:
        return DashboardControlService(store).cancel_run(run_id)

    @app.post(
        f"{API_PREFIX}/runs/{{run_id}}/resume",
        response_model=EnqueueRunResponse,
        status_code=202,
        openapi_extra=_EMPTY_RUN_BODY_OPENAPI,
    )
    async def resume_run(
        run_id: Annotated[str, PathParam(min_length=1, max_length=96, pattern=_ID_PATTERN)],
        idempotency_key: Annotated[
            str, Header(alias="Idempotency-Key", min_length=1, max_length=128)
        ],
        request: Request,
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
    ) -> EnqueueRunResponse:
        await _validate_empty_run_body(request)
        return DashboardControlService(store).resume_run(run_id, idempotency_key)

    @app.post(f"{API_PREFIX}/comparisons", response_model=ComparisonResponse)
    def compare_runs(
        comparison: ComparisonRequest,
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
    ) -> ComparisonResponse:
        return DashboardReadService(store).compare(comparison)

    @app.get(f"{API_PREFIX}/runs/{{run_id}}/export")
    def export_run(
        run_id: Annotated[str, PathParam(min_length=1, max_length=96, pattern=_ID_PATTERN)],
        store: SQLiteStore = Depends(store_dependency),  # noqa: B008
        format: Annotated[Literal["json", "csv"], Query()] = "json",
    ) -> Response:
        service = DashboardReadService(store)
        if format == "json":
            return JSONResponse(
                content=service.export_document(run_id),
                headers={"Content-Disposition": f'attachment; filename="{run_id}.json"'},
            )
        detail = service.experiment_detail(run_id)
        csv_text = render_task_csv(
            service.csv_rows(run_id),
            experiment_id=run_id,
            experiment_name=detail.name,
            mode=detail.mode,
            run_manifest_hash=detail.run_manifest_hash,
            score_comparability_key=detail.score_comparability_key,
        )
        return Response(
            content=csv_text,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{run_id}.csv"'},
        )

    return app


def _error_response(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    details: dict[str, object],
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "unavailable")
    envelope = ErrorEnvelope(
        error=ErrorDetail(
            code=code,
            message=message,
            details=details,
            request_id=request_id,
        )
    )
    return JSONResponse(status_code=status_code, content=envelope.model_dump(mode="json"))


async def _validate_empty_run_body(request: Request) -> None:
    body = await request.body()
    if not body:
        return
    media_type = request.headers.get("content-type", "").split(";", maxsplit=1)[0]
    if media_type.strip().lower() != "application/json":
        raise DashboardError(
            "VALIDATION_ERROR",
            "run requests accept only an empty JSON object as a request body",
            status_code=422,
        )
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise DashboardError(
            "VALIDATION_ERROR",
            "run requests accept only an empty JSON object as a request body",
            status_code=422,
        ) from exc
    try:
        EmptyRunRequest.model_validate(payload)
    except ValidationError as exc:
        raise DashboardError(
            "VALIDATION_ERROR",
            "run requests accept only an empty JSON object as a request body",
            status_code=422,
        ) from exc


def _worker_health(store: SQLiteStore) -> dict[str, str | None]:
    status = store.worker_health()
    return {
        "status": status.status,
        "worker_id": status.worker_id,
        "last_seen_at": status.last_seen_at,
    }


app = create_app()
