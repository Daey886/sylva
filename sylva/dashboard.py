"""Sylva 新版页面：静态文件托管 + 旧只读端点兼容。旧单文件看板见备份。"""
from pathlib import Path

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from sylva.primitives import SylvaKernel

WEB_DIR = Path(__file__).parent / "web"


def mount_dashboard(app: FastAPI, kernel: SylvaKernel) -> None:
    if (WEB_DIR / "css").exists():
        app.mount("/static/css", StaticFiles(directory=WEB_DIR / "css"), name="sylva-css")
    if (WEB_DIR / "js").exists():
        app.mount("/static/js", StaticFiles(directory=WEB_DIR / "js"), name="sylva-js")

    @app.get("/", include_in_schema=False)
    def dashboard() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html", media_type="text/html; charset=utf-8")

    @app.get("/rings")
    def list_rings(limit: int = Query(default=500, ge=1, le=2000)) -> dict:
        return {"rings": kernel.store.list_rings(limit=limit)}

    @app.get("/stats")
    def stats() -> dict:
        return kernel.store.stats()

    @app.get("/checkpoint")
    def latest_checkpoint() -> dict | None:
        cp = kernel.store.get_latest_checkpoint()
        if cp is None:
            return None
        return {"session_id": cp[0], "context": cp[1]}
