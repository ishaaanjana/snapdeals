"""SnapDeals Python Web Application (FastAPI + Gemini Vision + Live Store Prices)."""

from __future__ import annotations

import os
from pathlib import Path
import time
from typing import Optional

import uvicorn
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from app.artwork import render_artwork_svg
from app.scanner import decode_data_url, run_live_scan


def _load_dotenv(env_path: Path) -> None:
    """Load key=value pairs from .env if present without overwriting existing env vars."""
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, val)
    except Exception:
        pass


_load_dotenv(Path(__file__).resolve().parent / ".env")

app = FastAPI(title="SnapDeals", version="2.0.0")
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect width="64" height="64" rx="14" fill="#5B1631"/>'
    '<path d="M32 13l4.5 14.5L51 32l-14.5 4.5L32 51l-4.5-14.5L13 32l14.5-4.5z" fill="#E6B84C"/>'
    "</svg>"
)


class CompareRequest(BaseModel):
    custom_name: str
    gemini_api_key: Optional[str] = None
    serpapi_api_key: Optional[str] = None
    serper_api_key: Optional[str] = None
    free_delivery_only: bool = False
    cod_only: bool = False
    in_stock_only: bool = False


class ScanJsonRequest(BaseModel):
    source: str = "upload"
    query_text: Optional[str] = None
    data_url: Optional[str] = None
    file_name: str = ""
    gemini_api_key: Optional[str] = None
    serpapi_api_key: Optional[str] = None
    serper_api_key: Optional[str] = None
    cloud_vision_api_key: Optional[str] = None
    free_delivery_only: bool = False
    cod_only: bool = False
    in_stock_only: bool = False


def _format_scan_response(result: dict) -> JSONResponse:
    product = result.get("product")
    art_variant = product.get("artwork_variant", "backpack-black") if product else "backpack-black"
    return JSONResponse(
        {
            "status": result.get("status", "ok"),
            "error": result.get("error", ""),
            "scan": result.get("scan", {}),
            "product": product,
            "offers": result.get("offers", []),
            "direct_links": result.get("direct_links", []),
            "artwork_svg": render_artwork_svg(art_variant, "matched-artwork") if product else "",
            "mini_artwork_svg": render_artwork_svg(art_variant, "matched-artwork-mini") if product else "",
        }
    )


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    return Response(content=_FAVICON_SVG, media_type="image/svg+xml")


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "gemini_configured": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
        "serpapi_configured": bool(os.environ.get("SERPAPI_API_KEY", "").strip()),
        "serper_configured": bool(os.environ.get("SERPER_API_KEY", "").strip()),
        "cloud_vision_configured": bool(os.environ.get("CLOUD_VISION_API_KEY", "").strip()),
    }


@app.get("/api/artwork/{variant}")
def get_artwork(variant: str) -> Response:
    svg = render_artwork_svg(variant)
    return Response(content=svg, media_type="image/svg+xml")


_ASSET_VERSION = str(int(time.time()))


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "asset_version": _ASSET_VERSION,
            "server_has_gemini": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
            "server_has_serpapi": bool(os.environ.get("SERPAPI_API_KEY", "").strip()),
            "server_has_serper": bool(os.environ.get("SERPER_API_KEY", "").strip()),
            "server_has_cloud_vision": bool(os.environ.get("CLOUD_VISION_API_KEY", "").strip()),
        },
    )


@app.post("/api/scan")
def api_scan(payload: ScanJsonRequest) -> JSONResponse:
    image_bytes: Optional[bytes] = None
    mime_type = "image/jpeg"

    if payload.data_url:
        try:
            image_bytes, mime_type = decode_data_url(payload.data_url)
        except ValueError as exc:
            return JSONResponse({"status": "error", "error": str(exc), "offers": []}, status_code=400)

    result = run_live_scan(
        source=payload.source,
        image_bytes=image_bytes,
        mime_type=mime_type,
        query_text=payload.query_text,
        gemini_api_key=payload.gemini_api_key,
        serpapi_api_key=payload.serpapi_api_key,
        serper_api_key=payload.serper_api_key,
        cloud_vision_api_key=payload.cloud_vision_api_key,
        free_delivery_only=payload.free_delivery_only,
        cod_only=payload.cod_only,
        in_stock_only=payload.in_stock_only,
    )
    return _format_scan_response(result)


@app.post("/api/scan-upload")
async def api_scan_upload(
    file: UploadFile = File(...),
    gemini_api_key: str = Form(""),
    serpapi_api_key: str = Form(""),
    serper_api_key: str = Form(""),
    cloud_vision_api_key: str = Form(""),
) -> JSONResponse:
    raw_bytes = await file.read()
    mime_type = file.content_type or "image/jpeg"
    result = run_live_scan(
        source="upload",
        image_bytes=raw_bytes,
        mime_type=mime_type,
        gemini_api_key=gemini_api_key,
        serpapi_api_key=serpapi_api_key,
        serper_api_key=serper_api_key,
        cloud_vision_api_key=cloud_vision_api_key,
    )
    return _format_scan_response(result)


@app.post("/api/compare")
def api_compare(payload: CompareRequest) -> JSONResponse:
    result = run_live_scan(
        source="search",
        query_text=payload.custom_name,
        gemini_api_key=payload.gemini_api_key,
        serpapi_api_key=payload.serpapi_api_key,
        serper_api_key=payload.serper_api_key,
        free_delivery_only=payload.free_delivery_only,
        cod_only=payload.cod_only,
        in_stock_only=payload.in_stock_only,
    )
    return _format_scan_response(result)


if __name__ == "__main__":
    host = os.environ.get("HOST") or ("0.0.0.0" if os.environ.get("RENDER") else "127.0.0.1")
    port = int(os.environ.get("PORT", "8080"))
    uvicorn.run("main:app", host=host, port=port, reload=False)
