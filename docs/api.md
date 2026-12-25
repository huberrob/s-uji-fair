# REST API

```
pip install -e .[api]
python -m s_uji.api --port 8000          # or: uvicorn s_uji.api:app;  docs: http://127.0.0.1:8000/docs
```

## Login (HTTP Basic)

All endpoints need a login. The users are read from a text file, one per line (`user = password`, `#` = comment).
The package ships `config/user.txt` with the user `demo` / `demo` (the API prints a warning while that login is active):

```
# user = password (hash from  s-uji-api --hash-password, or plain text)
demo  = demo
alice = pbkdf2_sha256$600000$<salt>$<hash>
```

```
s-uji-api --hash-password                          # asks for the password, prints the hash
s-uji-api --users /etc/s-uji/user.txt --port 8000  # or: S_UJI_USERS=/etc/s-uji/user.txt (also for uvicorn s_uji.api:app)
curl -u alice:secret -F "file=@document.pdf" https://example.org/identify
```

Without `--users` / `S_UJI_USERS` the file inside the package is used (`site-packages/s_uji/config/user.txt`): edit it there
or, better, keep your own file outside the package (it would be overwritten by an update). Put your own users in and
remove `demo` before the API can be reached from outside.

`--no-auth` switches the login off (only if a proxy in front does it). Notes: Basic authentication sends the password with
every request, so use HTTPS (Apache/nginx as proxy). A client with more than 10 failed logins per minute gets 429. Users
are read once at start (restart after changing the file). Browser pages on another origin send the header
`Authorization` (CORS allows it, see `S_UJI_CORS_ORIGINS`).

`POST /identify` identifies by value (file name + bytes) and returns the record shown above:

```
curl -F "file=@document.pdf" http://127.0.0.1:8000/identify                                  # multipart upload
curl --data-binary @document.pdf -H "Content-Type: application/octet-stream" \
     "http://127.0.0.1:8000/identify?filename=document.pdf"                                 # raw body + file name
```

Large files need not be uploaded completely: a client may send only the first 256 KiB (`head`) and the last 256 KiB (`tail`) plus the real size:

```
curl -F filename=big.pdf -F filesize=3000016 -F head=@head.bin -F tail=@tail.bin http://127.0.0.1:8000/identify
```

Those defaults are enough: the signatures look at most 256 KiB from the start and about 128 KiB from the end
(`FileMatcher.extents()`). A ZIP central directory (roughly 70 bytes per entry) must fit into the tail: 256 KiB are
enough for about 3 500 entries; archives with more entries need a larger tail. The server knows where the head ends, so ZIP/OOXML (docx, xlsx, pptx, ...) are read through
their directory at the end of the file (`SparseFile`); only entries that lie in the gap are not readable. Send `head` and
`tail` as two parts (one joined blob would hide the split point). In Python: `fm.identify(head + tail, name, size=N, head_len=len(head))`.

The file name is only used for extension rules and may be left out. Larger uploads than `S_UJI_MAX_BYTES`
(default 32 MB) give 413. `GET /health` reports the loaded signatures. A browser page on another origin may call the API if its origin is listed in `S_UJI_CORS_ORIGINS`
(comma separated, default `http://localhost:3000,https://localhost:3000`; `*` = any). The matcher is not thread-safe, so
identifications run one after the other.
