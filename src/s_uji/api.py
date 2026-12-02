"""REST API on top of the matcher (pip install -e .[api]).

    POST /identify    identify by value: a file name and the bytes of the file
    GET  /health      is the service up, how many signatures are loaded

Start:  python -m s_uji.api [--host 127.0.0.1] [--port 8000]      (or: uvicorn s_uji.api:app)
"""
from __future__ import annotations

import os
import sys
import threading
from typing import Optional

if __package__ in (None, ""):                      # started as a script (IDE "run file"): add src/ to the path
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from file_matcher.matcher import FileMatcher
else:
    from .matcher import FileMatcher

try:
    from fastapi import FastAPI, HTTPException, Query, Request
    from fastapi.concurrency import run_in_threadpool
    from fastapi.middleware.cors import CORSMiddleware
except ImportError as e:                           # pragma: no cover
    raise ImportError("the REST API needs FastAPI: pip install s_uji[api]") from e

MAX_BYTES = int(os.environ.get("FILE_MATCHER_MAX_BYTES", 256 * 1024 * 1024))   # upload limit (bytes)


def create_app(matcher: Optional[FileMatcher] = None, max_bytes: int = MAX_BYTES) -> FastAPI:
    """matcher=None: FileMatcher.cached() on the first request (signatures of the repository)."""
    app = FastAPI(title="s_uji", version="0.1.0",
                  description="File type identification with DROID (PRONOM) and Tika-style signatures.")
    state = {"fm": matcher}
    lock = threading.Lock()                       # the matcher is not thread-safe: one identification at a time

    def get_matcher() -> FileMatcher:
        with lock:
            if state["fm"] is None:
                state["fm"] = FileMatcher.cached()
            return state["fm"]

    def identify_locked(data: bytes, filename: Optional[str]):
        fm = get_matcher()
        with lock:
            return fm.identify(data, filename)

    @app.get("/health")
    async def health():
        fm = await run_in_threadpool(get_matcher)
        return {"status": "ok", "report": fm.report()}

    @app.post("/identify")
    async def identify(request: Request, filename: Optional[str] = Query(
            None, description="file name (raw body only; for multipart the name of the uploaded file is used)")):
        """Identify by value. Two ways to send the file:

        * multipart/form-data with the part `file` (file name and bytes of the upload; optional form field
          `filename` overrides the name of the upload),
        * the raw bytes as request body (any other Content-Type) plus `?filename=name.ext`.

        Returns {"filename", "filesize", "category", "identifiers": [...], "details": [...]};
        identifiers[0] is the preferred MIME type. The name is used for extension rules only; it may be empty."""
        ctype = request.headers.get("content-type", "").lower()
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > max_bytes + 4096:
            raise HTTPException(413, f"file larger than {max_bytes} bytes")
        if ctype.startswith("multipart/form-data"):
            form = await request.form()
            part = form.get("file")
            if part is None or not hasattr(part, "read"):
                raise HTTPException(422, 'multipart request needs a file part named "file"')
            data = await part.read()
            name = form.get("filename") or part.filename or filename
        else:
            data = await request.body()
            name = filename
        if len(data) > max_bytes:
            raise HTTPException(413, f"file larger than {max_bytes} bytes")
        return await run_in_threadpool(identify_locked, data, name)

    return app


app = create_app()


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="s_uji REST API")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
