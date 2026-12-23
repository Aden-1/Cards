"""Helpers for content-versioned static asset URLs and cache policy."""

from __future__ import annotations

import gzip
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import brotli
import rcssmin
import rjsmin
from flask import current_app, request, send_file, url_for
from werkzeug.utils import safe_join


def _asset_path(filename: str) -> Path:
    static_folder = current_app.static_folder
    if not static_folder:
        raise FileNotFoundError(f"Static asset folder is not configured: {filename}")

    joined_path = safe_join(static_folder, filename)
    if not joined_path:
        raise FileNotFoundError(f"Static asset path is invalid: {filename}")

    path = Path(joined_path)
    if not path.is_file():
        raise FileNotFoundError(f"Static asset does not exist: {filename}")
    return path


def asset_version(filename: str) -> str:
    """Return a short content hash for a checked-in static asset.

    The cache is invalidated when the file's size or nanosecond mtime changes,
    which keeps development responsive without making every template render
    reread the asset. The hash is derived from bytes, so a deploy that changes
    an asset always produces a new URL even if the release number is unchanged.
    """
    path = _asset_path(filename)
    stat = path.stat()
    signature = (stat.st_size, stat.st_mtime_ns)
    # Version the bytes the browser receives, even when minification changes.
    prepared = current_app.extensions.get('cards_precompressed', {}).get(filename)
    if prepared and prepared['signature'] == signature:
        return prepared['version']

    cache = current_app.extensions.setdefault("cards_static_asset_versions", {})
    cached = cache.get(filename)
    if cached and cached[0] == signature:
        return cached[1]

    digest = sha256(path.read_bytes()).hexdigest()[:16]
    cache[filename] = (signature, digest)
    return digest


def asset_url(filename: str) -> str:
    """Build the canonical URL for a content-versioned static asset."""
    return url_for("static", filename=filename, v=asset_version(filename))


def is_current_asset_version(filename: str, version: str | None) -> bool:
    """Return whether a static request carries the current content hash."""
    return bool(version) and version == asset_version(filename)


def _encoded_variant(data):
    # Different encodings of the same file need different strong validators.
    return data, sha256(data).hexdigest()


def prepare_static_assets(app):
    """Compress public text files once at web startup, outside the request path."""
    root = Path(app.static_folder)
    assets = {}
    for path in root.rglob('*'):
        if path.suffix not in {'.css', '.js', '.html', '.svg', '.webmanifest'} or not path.is_file():
            continue
        if path.is_symlink() or path.stat().st_size < app.config['COMPRESS_MIN_SIZE']:
            continue
        filename = path.relative_to(root).as_posix()
        stat = path.stat()
        source = path.read_bytes()
        # Only transform our own styles and scripts. Leave vendor files intact.
        if filename == 'app.css':
            source = rcssmin.cssmin(source.decode('utf-8')).encode('utf-8')
        elif filename in {'app.js', 'practice.js', 'quiz.js', 'quiz-launcher.js'}:
            source = rjsmin.jsmin(source.decode('utf-8')).encode('utf-8')
        version = sha256(source).hexdigest()[:16]
        # Keep compressed bytes outside the public directory. No build tools
        # or extra requests are needed, even when a new script is added.
        assets[filename] = {
            'signature': (stat.st_size, stat.st_mtime_ns),
            'identity': _encoded_variant(source),
            'version': version,
            'br': _encoded_variant(brotli.compress(source, quality=11, mode=brotli.MODE_TEXT)),
            'gzip': _encoded_variant(gzip.compress(source, compresslevel=9, mtime=0)),
        }
    app.extensions['cards_precompressed'] = assets


def precompressed_asset():
    """Serve an exact version with its own ETag and browser-selected encoding."""
    if request.endpoint != 'static' or request.method not in ('GET', 'HEAD'):
        return None
    filename = request.view_args['filename']
    asset = current_app.extensions.get('cards_precompressed', {}).get(filename)
    # The preceding canonical URL check has already verified the disk hash.
    if not asset or request.args.get('v') != asset['version']:
        return None
    encoding = request.accept_encodings.best_match(['br', 'gzip', 'identity'])
    if not encoding:
        encoding = 'identity'

    # send_file handles HEAD, ranges and revalidation. Flask-Compress skips
    # responses that already carry Content-Encoding and adds Vary as usual.
    data, etag = asset[encoding]
    response = send_file(BytesIO(data), download_name=filename, etag=etag)
    if encoding != 'identity':
        response.headers['Content-Encoding'] = encoding
    response.vary.add('Accept-Encoding')
    return response
