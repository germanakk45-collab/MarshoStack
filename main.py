import os
from contextlib import asynccontextmanager
from pathlib import Path
from time import perf_counter

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from database import Database
from routers.lessons import router
from services.learning import Learning, LearningError
from services.llm import ProviderError, Tutor

ROOT = Path(__file__).resolve().parent
JSON_BODY_LIMIT = 256 * 1024


def create_app(db_path: Path | None = None, tutor: Tutor | None = None) -> FastAPI:
    configured_db = os.getenv("MARSHO_DB_PATH")
    db = Database(db_path or (Path(configured_db) if configured_db else ROOT / "data" / "marshostack.sqlite3"))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.initialize()
        provider = tutor or Tutor()
        client = provider.http_client() if tutor is None else None
        if client is not None:
            provider.client = client
        app.state.learning = Learning(db, provider)
        try:
            yield
        finally:
            if client is not None:
                await client.aclose()
            db.engine.dispose()

    app = FastAPI(title="MarshoStack", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.middleware("http")
    async def browser_boundary(request: Request, call_next):
        started = perf_counter()
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            if (origin is not None and origin != f"{request.url.scheme}://{request.headers.get('host')}"
                or request.headers.get("sec-fetch-site") not in {None, "same-origin"}):
                return JSONResponse({"detail": "Запрос с другого сайта отклонён."}, status_code=403)
            if request.method != "DELETE":
                if request.headers.get("content-type", "").split(";")[0] != "application/json":
                    return JSONResponse({"detail": "Ожидается JSON."}, status_code=415)
                length = request.headers.get("content-length", "")
                if not length.isascii() or not length.isdigit():
                    return JSONResponse({"detail": "Не указана длина запроса."}, status_code=411)
                if (len(length) > len(str(JSON_BODY_LIMIT)) or int(length) > JSON_BODY_LIMIT
                        or len(await request.body()) > JSON_BODY_LIMIT):
                    return JSONResponse({"detail": "Запрос слишком длинный."}, status_code=413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Server-Timing"] = f"app;dur={(perf_counter() - started) * 1000:.1f}"
        return response

    @app.exception_handler(LearningError)
    async def learning_error(_request, error):
        return JSONResponse({"detail": str(error)}, status_code=error.status)

    @app.exception_handler(ProviderError)
    async def provider_error(_request, error):
        return JSONResponse({"detail": str(error)}, status_code=503)

    @app.get("/license", include_in_schema=False)
    def license_text():
        return FileResponse(ROOT / "LICENSE", media_type="text/plain")

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(ROOT / "static" / "courses.html")

    @app.get("/studio", include_in_schema=False)
    def studio():
        return FileResponse(ROOT / "static" / "index.html")

    @app.get("/notice", include_in_schema=False)
    def notice():
        return FileResponse(ROOT / "NOTICE.md", media_type="text/plain")

    app.include_router(router)
    app.mount("/static", StaticFiles(directory=ROOT / "static", check_dir=False), name="static")
    return app


app = create_app()
