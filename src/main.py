"""FastAPI app: chat, ops and eval routes; serves the built React app."""

# ==========================================
# 1. SETUP
# ==========================================
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

# Built by `npm run build` in frontend/. The Dockerfile copies it to the same place.
FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"

app = FastAPI(title="Dellivery Agent")


# ==========================================
# 2. HEALTH
# ==========================================
@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check for a quick smoke test."""
    return {"status": "ok"}


# ==========================================
# 3. REACT APP
# ==========================================
# Registered last, so every API route above wins over this catch-all.
@app.get("/{path:path}", include_in_schema=False)
def react_app(path: str) -> FileResponse:
    """Serve a built file if there is one, else index.html so React routes /chat/:token and /ops."""
    # An unknown API path is a 404, not the React page.
    if path == "api" or path.startswith("api/"):
        raise HTTPException(status_code=404)

    dist = FRONTEND_DIST.resolve()
    requested = (dist / path).resolve()
    # is_relative_to stops "../" paths from reading files outside the build folder.
    if path and requested.is_relative_to(dist) and requested.is_file():
        return FileResponse(requested)

    index = dist / "index.html"
    if not index.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(index)
