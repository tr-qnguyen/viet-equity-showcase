"""Read-only HTTP API (FastAPI) for the Viet Equity frontend. Run: uvicorn viet_api:app

The API never writes, never calls a model and never exposes SQLite: it serves the envelopes built by api_services.
Set VIET_API_CORS_ORIGINS to a comma-separated list of allowed origins (default: none)."""
import os
import threading
from typing import Optional

from fastapi import APIRouter, Body, FastAPI, Query
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

import valuation_engine
from api_services import NotFound, Services

VERSION = "1.0.0"
STATEMENT_NAMES = "balance_sheet|income_statement|cash_flow"


def _warm(svc: Services) -> None:
    """Readiness table (~20 s) and the 50 company reports the screener asks for at once (~15 s cold)."""
    svc.readiness()
    for ticker in svc.tickers:
        svc.metrics(ticker)


def create_app(services: Optional[Services] = None) -> FastAPI:
    svc = services or Services()
    if os.environ.get("VIET_WARM_CACHE") == "1":       # beta: build the slow caches before the first visitor needs them
        threading.Thread(target=_warm, args=(svc,), daemon=True).start()
    app = FastAPI(title="Viet Equity API", version=VERSION, description=(
        "Read-only data contract for the 50-company universe. Every response is "
        "{status, data, meta, notes}; missing data is a status, never an error."))
    origins = [o.strip() for o in os.environ.get("VIET_API_CORS_ORIGINS", "").split(",") if o.strip()]
    if origins:
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"], allow_headers=["*"])

    @app.exception_handler(NotFound)
    async def not_found(_request, exc: NotFound):
        return JSONResponse(status_code=404, content={"error": {"code": "NOT_FOUND", "message": str(exc)}})

    @app.exception_handler(valuation_engine.ValuationError)
    async def invalid_valuation(_request, exc: valuation_engine.ValuationError):
        return JSONResponse(status_code=422, content={"error": {"code": "INVALID_VALUATION", "message": str(exc),
                                                                "problems": exc.problems}})

    @app.exception_handler(RequestValidationError)
    async def invalid(_request, exc: RequestValidationError):
        problems = [f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()]
        return JSONResponse(status_code=422, content={"error": {"code": "INVALID_REQUEST", "message": "; ".join(problems)}})

    router = APIRouter(prefix="/api/v1")

    @router.get("/health")
    def health():
        return {"status": "OK", "version": VERSION, "universe": len(svc.tickers)}

    @router.get("/coverage")
    def coverage_matrix():
        return svc.coverage_matrix()

    @router.get("/readiness")
    def readiness():
        return svc.readiness()

    @router.get("/facilities")
    def facilities(year: Optional[int] = Query(None, ge=2000, le=2100), ticker: Optional[str] = None):
        return svc.facilities(year, ticker)

    @router.get("/companies")
    def companies(framework: Optional[str] = None, exchange: Optional[str] = None, q: Optional[str] = None,
                  limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
        return svc.companies(framework, exchange, q, limit, offset)

    @router.get("/companies/{ticker}")
    def company(ticker: str):
        return svc.company(ticker)

    @router.get("/companies/{ticker}/profile")
    def profile(ticker: str):
        return svc.profile(ticker)

    @router.get("/companies/{ticker}/financials")
    def financials(ticker: str, kind: str = Query("annual", pattern="^(annual|interim)$"),
                   statement: Optional[str] = Query(None, pattern=f"^({STATEMENT_NAMES})$"),
                   year: Optional[int] = Query(None, ge=2000, le=2100), limit: int = Query(200, ge=1, le=1000),
                   offset: int = Query(0, ge=0)):
        return svc.statements(ticker, kind, statement, year, limit, offset)

    @router.get("/companies/{ticker}/metrics")
    def metrics(ticker: str):
        return svc.metrics(ticker)

    @router.get("/companies/{ticker}/prices")
    def prices(ticker: str):
        return svc.prices(ticker)

    @router.get("/companies/{ticker}/valuation")
    def valuation(ticker: str):
        return svc.valuation(ticker)

    @router.get("/companies/{ticker}/valuation-inputs")
    def valuation_inputs(ticker: str):
        return svc.valuation_inputs(ticker)

    # The only POST routes: stateless calculations (nothing is written anywhere; owner decision V1, 2026-11-30).
    @router.post("/valuation/compute")
    def valuation_compute(body: dict = Body(...)):
        return svc.valuation_compute(body)

    @router.post("/valuation/export.xlsx")
    def valuation_export(body: dict = Body(...)):
        name = f"valuation_{str(body.get('ticker', 'x')).upper()[:5]}_{str(body.get('price_date', ''))[:10]}.xlsx"
        return Response(svc.valuation_export(body), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @router.get("/companies/{ticker}/industry")
    def industry(ticker: str):
        return svc.industry(ticker)

    @router.get("/companies/{ticker}/peers")
    def peers(ticker: str):
        return svc.peers(ticker)

    @router.get("/companies/{ticker}/relationships")
    def relationships(ticker: str):
        return svc.relationships(ticker)

    @router.get("/companies/{ticker}/news")
    def news(ticker: str, limit: int = Query(20, ge=1, le=100)):
        return svc.news(ticker, limit)

    @router.get("/companies/{ticker}/news/excluded")
    def news_excluded(ticker: str, limit: int = Query(50, ge=1, le=200)):
        return svc.news_excluded(ticker, limit)

    @router.get("/calendar")
    def calendar_all(past_days: int = Query(60, ge=0, le=730), days: int = Query(365, ge=1, le=730)):
        return svc.calendar(None, past_days, days)

    @router.get("/companies/{ticker}/calendar")
    def calendar(ticker: str, past_days: int = Query(60, ge=0, le=730), days: int = Query(365, ge=1, le=730)):
        return svc.calendar(ticker, past_days, days)

    @router.get("/companies/{ticker}/event-threads")
    def event_threads(ticker: str):
        return svc.event_threads(ticker)

    @router.get("/companies/{ticker}/developments")
    def developments(ticker: str):
        return svc.developments(ticker)

    @router.get("/companies/{ticker}/analysis")
    def analysis(ticker: str):
        return svc.analysis(ticker)

    @router.get("/companies/{ticker}/coverage")
    def coverage(ticker: str):
        return svc.coverage(ticker)

    app.include_router(router)
    return app


app = create_app()
