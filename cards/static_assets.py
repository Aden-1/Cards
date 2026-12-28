"""Helpers for content-versioned static asset URLs and cache policy."""

from __future__ import annotations

import argparse
import gzip
import json
import os
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import brotli
import rcssmin
import rjsmin
from flask import current_app, request, send_file, url_for
from werkzeug.utils import safe_join


STATIC_ASSET_MANIFEST_SCHEMA = 2
STATIC_ASSET_MANIFEST_NAME = 'manifest.json'
STATIC_ASSET_BUILD_DIR_NAME = 'static_assets'
DEFAULT_COMPRESS_MIN_SIZE = 500
_COMPRESSIBLE_SUFFIXES = {'.css', '.js', '.html', '.svg', '.webmanifest'}
_MINIFIED_CSS_FILES = {'app.css'}
_MINIFIED_JS_FILES = {'app.js', 'practice.js', 'quiz.js', 'quiz-launcher.js'}
_VARIANT_ENCODINGS = ('identity', 'br', 'gzip')
_VARIANT_SUFFIXES = {'identity': '.identity', 'br': '.br', 'gzip': '.gz'}
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATIC_DIR = PROJECT_ROOT / 'static'
DEFAULT_BUILD_DIR = PROJECT_ROOT / 'build' / STATIC_ASSET_BUILD_DIR_NAME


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


def _source_signature(raw_source: bytes) -> str:
    """Hash raw source bytes for startup build validation."""
    return sha256(raw_source).hexdigest()


def _runtime_signature(stat) -> tuple[int, int]:
    """Return the cheap size/mtime key used for runtime cache checks."""
    return (stat.st_size, stat.st_mtime_ns)


def asset_version(filename: str) -> str:
    """Return a short content hash for a checked-in static asset.

    The cache is invalidated when the file's size or nanosecond mtime changes,
    which keeps development responsive without making every template render
    reread the asset. The hash is derived from bytes, so a deploy that changes
    an asset always produces a new URL even if the release number is unchanged.
    """
    path = _asset_path(filename)
    signature = _runtime_signature(path.stat())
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


def _default_build_dir(static_root) -> Path:
    return Path(static_root).resolve().parent / 'build' / STATIC_ASSET_BUILD_DIR_NAME


def _default_compress_min_size() -> int:
    raw = os.environ.get('COMPRESS_MIN_SIZE')
    if raw is None:
        return DEFAULT_COMPRESS_MIN_SIZE
    try:
        return int(raw)
    except ValueError:
        return DEFAULT_COMPRESS_MIN_SIZE


def _static_asset_paths(static_root, min_size):
    root = Path(static_root)
    if not root.is_dir():
        return []
    assets = []
    for path in root.rglob('*'):
        if path.suffix not in _COMPRESSIBLE_SUFFIXES or not path.is_file() or path.is_symlink():
            continue
        if path.stat().st_size < min_size:
            continue
        assets.append((path.relative_to(root).as_posix(), path))
    assets.sort(key=lambda item: item[0])
    return assets


def _minify_source(filename: str, source: bytes) -> bytes:
    # Only transform our own styles and scripts. Leave vendor files intact.
    if filename in _MINIFIED_CSS_FILES:
        return rcssmin.cssmin(source.decode('utf-8')).encode('utf-8')
    if filename in _MINIFIED_JS_FILES:
        return rjsmin.jsmin(source.decode('utf-8')).encode('utf-8')
    return source


def _prepare_asset_payload(filename: str, raw_source: bytes) -> dict:
    source = _minify_source(filename, raw_source)
    version = sha256(source).hexdigest()[:16]
    return {
        'source_hash': _source_signature(raw_source),
        'identity': _encoded_variant(source),
        'version': version,
        'br': _encoded_variant(brotli.compress(source, quality=11, mode=brotli.MODE_TEXT)),
        'gzip': _encoded_variant(gzip.compress(source, compresslevel=9, mtime=0)),
    }


def _prepare_from_source(static_root, min_size) -> dict:
    assets = {}
    for filename, path in _static_asset_paths(static_root, min_size):
        prepared = _prepare_asset_payload(filename, path.read_bytes())
        # Runtime checks stay cheap; raw hashes are only needed for build manifests.
        prepared['signature'] = _runtime_signature(path.stat())
        prepared.pop('source_hash')
        assets[filename] = prepared
    return assets


def _safe_build_path(root, relative) -> Path:
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError('Invalid asset build path.')
    joined = safe_join(str(root), relative)
    if not joined:
        raise ValueError('Invalid asset build path.')
    return Path(joined)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.tmp')
    try:
        temporary.write_bytes(data)
        temporary.replace(path)
    finally:
        if temporary.exists():
            try:
                temporary.unlink()
            except OSError:
                pass


def _variant_filename(filename: str, encoding: str) -> str:
    return f'{filename}{_VARIANT_SUFFIXES[encoding]}'


def build_static_assets(static_root=None, build_root=None, *, min_size=None) -> dict:
    """Write compressed static bytes, hashes and ETags outside the public tree."""
    static_root = Path(static_root) if static_root is not None else DEFAULT_STATIC_DIR
    build_root = Path(build_root) if build_root is not None else _default_build_dir(static_root)
    if min_size is None:
        min_size = _default_compress_min_size()

    manifest = {
        'schema': STATIC_ASSET_MANIFEST_SCHEMA,
        'assets': {},
    }
    for filename, path in _static_asset_paths(static_root, min_size):
        prepared = _prepare_asset_payload(filename, path.read_bytes())
        variants = {}
        for encoding in _VARIANT_ENCODINGS:
            data, etag = prepared[encoding]
            relative = _variant_filename(filename, encoding)
            _atomic_write_bytes(_safe_build_path(build_root, relative), data)
            variants[encoding] = {'file': relative, 'etag': etag}
        manifest['assets'][filename] = {
            'signature': prepared['source_hash'],
            'version': prepared['version'],
            'variants': variants,
        }

    manifest_bytes = json.dumps(
        manifest, sort_keys=True, separators=(',', ':'),
    ).encode('utf-8')
    _atomic_write_bytes(build_root / STATIC_ASSET_MANIFEST_NAME, manifest_bytes)
    return manifest


def _valid_hash(value, length):
    return (
        isinstance(value, str)
        and len(value) == length
        and all(char in '0123456789abcdef' for char in value)
    )


def _build_variant_path(build_root, relative):
    try:
        path = _safe_build_path(build_root, relative)
    except (TypeError, ValueError):
        return None
    if path.is_symlink() or not path.is_file():
        return None
    try:
        path.resolve().relative_to(Path(build_root).resolve())
    except (OSError, ValueError):
        return None
    return path


def load_prepared_assets(static_root, build_root, *, min_size) -> dict | None:
    """Load validated build bytes, returning None when the build is unusable."""
    try:
        manifest_path = Path(build_root) / STATIC_ASSET_MANIFEST_NAME
        if manifest_path.is_symlink() or not manifest_path.is_file():
            return None
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        if not isinstance(manifest, dict) or manifest.get('schema') != STATIC_ASSET_MANIFEST_SCHEMA:
            return None
        entries = manifest.get('assets')
        if not isinstance(entries, dict):
            return None

        current = {
            filename: path
            for filename, path in _static_asset_paths(static_root, min_size)
        }
        # Added or removed source files make the whole build stale.
        if set(entries) != set(current):
            return None

        prepared = {}
        for filename in sorted(current):
            path = current[filename]
            entry = entries.get(filename)
            if not isinstance(entry, dict):
                return None
            signature = entry.get('signature')
            current_source_hash = _source_signature(path.read_bytes())
            if not _valid_hash(signature, 64) or signature != current_source_hash:
                return None
            version = entry.get('version')
            if not _valid_hash(version, 16):
                return None
            variants = entry.get('variants')
            if not isinstance(variants, dict):
                return None
            decoded = {}
            for encoding in _VARIANT_ENCODINGS:
                variant = variants.get(encoding)
                if not isinstance(variant, dict):
                    return None
                relative = variant.get('file')
                etag = variant.get('etag')
                if not _valid_hash(etag, 64):
                    return None
                variant_path = _build_variant_path(build_root, relative)
                if variant_path is None:
                    return None
                data = variant_path.read_bytes()
                if sha256(data).hexdigest() != etag:
                    return None
                decoded[encoding] = (data, etag)
            if decoded['identity'][1][:16] != version:
                return None
            prepared[filename] = {
                'signature': _runtime_signature(path.stat()),
                'identity': decoded['identity'],
                'version': version,
                'br': decoded['br'],
                'gzip': decoded['gzip'],
            }
        return prepared
    except Exception:
        # Missing, stale, or corrupt build output falls back to startup compression.
        return None


def prepare_static_assets(app):
    """Load validated build bytes once at startup, or compress public text files."""
    static_root = Path(app.static_folder)
    min_size = app.config['COMPRESS_MIN_SIZE']
    configured_build_dir = app.config.get('STATIC_ASSET_BUILD_DIR')
    build_root = (
        Path(configured_build_dir) if configured_build_dir else _default_build_dir(static_root)
    )
    try:
        assets = load_prepared_assets(static_root, build_root, min_size=min_size)
    except Exception:
        assets = None
    if assets is None:
        assets = _prepare_from_source(static_root, min_size)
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


def main(argv=None):
    parser = argparse.ArgumentParser(description='Build compressed static assets.')
    parser.add_argument('--build', action='store_true', help='Generate static asset build output.')
    parser.add_argument('--static-dir', type=Path, default=DEFAULT_STATIC_DIR)
    parser.add_argument('--build-dir', type=Path, default=None)
    parser.add_argument('--min-size', type=int, default=None)
    args = parser.parse_args(argv)
    if not args.build:
        parser.error('--build is required')
    manifest = build_static_assets(
        args.static_dir,
        args.build_dir,
        min_size=args.min_size,
    )
    print(f"Built {len(manifest['assets'])} static assets.")


if __name__ == '__main__':
    main()
