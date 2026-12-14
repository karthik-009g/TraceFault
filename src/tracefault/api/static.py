"""Optional same-origin local static workbench. Never serve arbitrary paths."""
from pathlib import Path
from fastapi.staticfiles import StaticFiles

def mount_workbench(app, root):
    path=Path(root).resolve(strict=True)
    if not path.is_dir() or not (path/"index.html").is_file() or not (path/"_next").is_dir():
        raise ValueError("built workbench export required")
    @app.middleware("http")
    async def static_headers(request,call_next):
        response=await call_next(request)
        if request.url.path=="/workbench" or request.url.path.startswith("/workbench/"):
            response.headers["Content-Security-Policy"]=(
                "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; "
                "base-uri 'none'; form-action 'self'")
            response.headers["Referrer-Policy"]="no-referrer"
            response.headers["X-Content-Type-Options"]="nosniff"
            response.headers["Cache-Control"]="no-store"
        return response
    app.mount("/workbench",StaticFiles(directory=path,html=True),name="workbench")
