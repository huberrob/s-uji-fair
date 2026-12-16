"""REST API on top of the matcher (pip install -e .[api]).

    GET  /            web page: drop files, only start and end of large files are sent
    POST /identify    identify by value: a file name and the bytes of the file
    GET  /health      is the service up, how many signatures are loaded

Start:  python -m s_uji.api [--host 127.0.0.1] [--port 8000]      (or: uvicorn s_uji.api:app)
"""
from __future__ import annotations

import getpass
import os
import sys
import threading
from pathlib import Path
from typing import Optional

if __package__ in (None, ""):                      # started as a script (IDE "run file"): add src/ to the path
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from s_uji.identify import FileMatcher
    from s_uji import auth as authlib
else:
    from .identify import FileMatcher
    from . import auth as authlib

try:
    from fastapi import Depends, FastAPI, HTTPException, Query, Request
    from fastapi.security import HTTPBasic, HTTPBasicCredentials
    from fastapi.concurrency import run_in_threadpool
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import HTMLResponse
except ImportError as e:                           # pragma: no cover
    raise ImportError("the REST API needs FastAPI: pip install s-uji-fair[api]") from e

MAX_BYTES = int(os.environ.get("S_UJI_MAX_BYTES", 32 * 1024 * 1024))   # upload limit (bytes)
# Origins of web pages that may call the API from a browser (CORS), comma separated; "*" = any origin.
# The page served by this API itself (GET /) is same-origin and needs no entry.
DEFAULT_CORS_ORIGINS = ["http://localhost:3000", "https://localhost:3000"]
CORS_ORIGINS = [o.strip() for o in os.environ.get("S_UJI_CORS_ORIGINS", "").split(",") if o.strip()] or DEFAULT_CORS_ORIGINS


def create_app(matcher: Optional[FileMatcher] = None, max_bytes: int = MAX_BYTES,
               cors_origins: Optional[list] = None, users=None, auth: bool = True) -> FastAPI:
    """matcher=None: FileMatcher.cached() on the first request (the signatures shipped with the package).
    cors_origins: origins allowed to call the API from a browser (default: S_UJI_CORS_ORIGINS or localhost:3000).
    auth: HTTP Basic authentication for all endpoints (False = open). users: path of the users file (see auth.py)
    or a dict {user: password}; default: S_UJI_USERS, else config/user.txt of the package (user demo)."""
    if auth:
        user_map, user_file = (dict(users), None) if isinstance(users, dict) else authlib.load_users(users)
        security, throttle = HTTPBasic(realm="s-uji"), authlib.Throttle()
        dummy = authlib.hash_password("x", iterations=1000)           # same work for unknown users (no timing hint)

        def require_login(request: Request, cred: HTTPBasicCredentials = Depends(security)):
            client = request.client.host if request.client else "?"
            if throttle.blocked(client):
                raise HTTPException(429, "too many failed logins; wait a minute", headers={"Retry-After": "60"})
            stored = user_map.get(cred.username)
            ok = authlib.check_password(cred.password, stored if stored is not None else dummy)
            if stored is None or not ok:
                throttle.failed(client)
                raise HTTPException(401, "wrong user name or password", headers={"WWW-Authenticate": 'Basic realm="s-uji"'})
            return cred.username
        dependencies = [Depends(require_login)]
    else:
        dependencies = []
    app = FastAPI(title="s_uji", version="0.1.0", dependencies=dependencies,
                  description="File type identification with DROID (PRONOM) and Tika-style signatures.")
    app.state.auth_users = user_map if auth else None
    app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS if cors_origins is None else cors_origins,
                       allow_credentials=False,           # no cookies or logins are used; "*" would be refused with credentials
                       allow_methods=["GET", "POST"], allow_headers=["*"])
    state = {"fm": matcher}
    lock = threading.Lock()                       # the matcher is not thread-safe: one identification at a time

    def get_matcher() -> FileMatcher:
        with lock:
            if state["fm"] is None:
                state["fm"] = FileMatcher.cached()
            return state["fm"]

    def identify_locked(data: bytes, filename: Optional[str], size: Optional[int] = None, head_len: Optional[int] = None,
                        extract: bool = False):
        fm = get_matcher()
        with lock:
            if extract:
                from .extract import identify_and_extract  # imported on first use

                return identify_and_extract(data, filename, matcher=fm, size=size, head_len=head_len)
            kw = {} if size is None else {"size": size}
            if head_len is not None:
                kw["head_len"] = head_len
            return fm.identify(data, filename, **kw)

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def index():
        return HTMLResponse((Path(__file__).parent / "web" / "index.html").read_text(encoding="utf-8"))

    @app.get("/health")
    async def health():
        fm = await run_in_threadpool(get_matcher)
        return {"status": "ok", "report": fm.report()}

    @app.post("/identify")
    async def identify(request: Request, filename: Optional[str] = Query(
            None, description="file name (raw body only; for multipart the name of the uploaded file is used)"),
            extract: bool = Query(False, description="also return the variables and text of the file (\"content\")")):
        """Identify by value. Two ways to send the file:

        * multipart/form-data with the part `file` (file name and bytes of the upload; optional form field
          `filename` overrides the name of the upload),
        * the raw bytes as request body (any other Content-Type) plus `?filename=name.ext`,
        * for large files, only the start and the end: multipart with the parts `head` and `tail` and the form field
          `filesize` (real size of the file in bytes). Send the first and the last 1 MiB
          (what the web page does; at least 256 KiB / 128 KiB are needed for the signatures); the matcher joins both parts and uses `filesize` as size. Containers
          (ZIP, OLE2) are read through their directory at the end; entries in the missing middle cannot be read.

        Returns {"filename", "filesize", "category", "identifiers": [...], "details": [...]};
        identifiers[0] is the preferred MIME type. With `?extract=true` also "content": {"variables", "text",
        "method", "complete", "warnings", "metadata", "metadata_raw"} (s_uji.extract; null if the file is neither a
        supported format nor text). The name is used for extension rules only; it may be empty."""
        ctype = request.headers.get("content-type", "").lower()
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > max_bytes + 4096:
            raise HTTPException(413, f"file larger than {max_bytes} bytes")
        if ctype.startswith("multipart/form-data"):
            form = await request.form()
            head, tail = form.get("head"), form.get("tail")
            if head is not None and hasattr(head, "read"):                # partial upload: start + end
                data = await head.read()
                head_len = len(data)
                if tail is not None and hasattr(tail, "read"):
                    data += await tail.read()
                try:
                    total = int(form.get("filesize"))
                except (TypeError, ValueError):
                    raise HTTPException(422, 'partial upload needs the form field "filesize" (integer)')
                if total < len(data):
                    raise HTTPException(422, '"filesize" is smaller than head + tail')
                if len(data) > max_bytes:
                    raise HTTPException(413, f"head + tail larger than {max_bytes} bytes")
                return await run_in_threadpool(identify_locked, data, form.get("filename") or filename, total, head_len,
                                                  extract)
            part = form.get("file")
            if part is None or not hasattr(part, "read"):
                raise HTTPException(422, 'multipart request needs a file part named "file" (or "head" + "tail" + "filesize")')
            data = await part.read()
            name = form.get("filename") or part.filename or filename
        else:
            data = await request.body()
            name = filename
        if len(data) > max_bytes:
            raise HTTPException(413, f"file larger than {max_bytes} bytes")
        return await run_in_threadpool(identify_locked, data, name, None, None, extract)

    return app


app = create_app()                                  # S_UJI_USERS = users file; without it config/user.txt of the package


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="s_uji REST API")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--users", help="users file, lines 'user = password' (default: S_UJI_USERS, else the package's config/user.txt)")
    ap.add_argument("--no-auth", action="store_true", help="no login at all (only behind a proxy that does the login)")
    ap.add_argument("--hash-password", action="store_true", help="ask for a password, print its hash for the users file, exit")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    if args.hash_password:
        pw = getpass.getpass("Password: ")
        if pw != getpass.getpass("Repeat: "):
            sys.exit("not the same")
        print(authlib.hash_password(pw))
        return
    import uvicorn
    served = create_app(users=args.users, auth=not args.no_auth)
    if args.no_auth:
        print("WARNING: authentication is switched off", file=sys.stderr)
    elif authlib.has_demo_login(served.state.auth_users):
        print("WARNING: login demo / demo is active; use your own users file (--users FILE, see README)", file=sys.stderr)
    uvicorn.run(served, host=args.host, port=args.port)


if __name__ == "__main__":
    main()