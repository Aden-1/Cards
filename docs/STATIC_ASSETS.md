# Static assets and cache invalidation

The app serves checked-in CSS and JavaScript through Flask's built-in static
handler. Templates call `asset_url(...)`, which appends the first 16
characters of a SHA-256 content hash as the `v` query parameter. For example,
the URL for `app.css` changes whenever its bytes change; no frontend build
system or release-specific environment variable is required.

## Precompressed build output

Run the standalone build before starting the web server:

```text
python cards/static_assets.py --build
```

The build creates `build/static_assets/manifest.json` plus ready identity,
Brotli (`.br`) and gzip (`.gz`) bytes and their hashes/ETags. The build stays
outside `static/`, is ignored by git, and does not import the Flask app or
require database, secret or mail configuration. Optional `--static-dir`,
`--build-dir` and `--min-size` arguments support local checks; `COMPRESS_MIN_SIZE`
defaults to 500 bytes, matching runtime configuration.

For Heroku's classic buildpack, the exact `bin/post_compile` line (LF line
ending, executable file) is:

```text
python cards/static_assets.py --build
```

At startup, `prepare_static_assets` validates the manifest by comparing the
SHA-256 of each raw source file with its recorded signature, then checks the
source file set, variant files and ETags. Because timestamps are ignored,
build output survives packaging steps that rewrite mtimes, while same-size and
same-timestamp source edits are still detected. Matching assets are loaded
directly from the ready bytes. If the build is missing, stale after a source
change, incomplete or corrupt, startup immediately compresses the source in
memory as the fallback, before the first request is served. Runtime asset
versions use a size and nanosecond-mtime signature cache, so unchanged assets
reuse the prepared version without rereading source bytes; a cache miss hashes
the file once and caches the result.

Current versioned assets are cached for one year with:

```text
Cache-Control: public, max-age=31536000, immutable
```

Flask continues to provide the file ETag and conditional `304 Not Modified`
behavior. Direct or unversioned `/static/...` requests receive
`no-cache, must-revalidate`. A versioned URL with an old or invalid hash is
redirected to the current content-hash URL, preventing an origin response
from associating new bytes with an old immutable URL.

Authenticated, private, unlisted-token, and CSRF-bearing HTML responses are
`no-store, private`. A small allowlist of anonymous public pages receives
`Cache-Control: public, max-age=60` and `X-Cards-Public: 1`. The service worker
will cache only navigation responses carrying that explicit marker; it cannot
cache account pages, private content, or share-token pages. Runtime public-page
storage is capped at 40 entries, while the text-only offline fallback and core
CSS/JavaScript use a separately versioned cache.

`/service-worker.js` is served with `Service-Worker-Allowed: /` and `no-cache`
so updates are revalidated. The web manifest intentionally contains no image
or video assets.

## Deployment workflow

1. Change the asset files and run the audit:

   ```powershell
   .\.venv\Scripts\python.exe scripts/audit_static_assets.py
   ```

2. Keep `bin/post_compile` configured with the build line above so the release
   serves precompressed bytes. The build does not produce tracked files, and
   raw-source signatures keep it valid if packaging later rewrites timestamps.

3. Deploy the same application release as usual. If the build output is
   unavailable or stale, startup falls back to the in-memory compressor and
   computes the current content hashes before serving the first request.

4. Do not rename or manually reuse an old `v` value for changed asset bytes.
   The application computes hashes from the deployed files and redirects stale
   versioned requests to the canonical URL.

The audit is intentionally small and dependency-free so it works locally,
under SQLite development, and on Heroku's Python runtime.
