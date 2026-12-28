"""Temporary-directory validation for static asset build and runtime fallback."""

from hashlib import sha256
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import brotli
from flask import Flask
import rcssmin

from cards import static_assets


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'cards' / 'static_assets.py'


class StaticAssetBuildTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.static = self.root / 'static'
        self.build = self.root / 'build' / 'static_assets'
        (self.static / 'vendor').mkdir(parents=True)
        self.css_source = '/* comment */\nbody {\n    color: red;\n    margin: 0;\n}\n'
        self.js_source = '// comment\nfunction greet(name) {\n    return "hello " + name;\n}\n'
        (self.static / 'app.css').write_text(self.css_source, encoding='utf-8')
        (self.static / 'app.js').write_text(self.js_source, encoding='utf-8')
        (self.static / 'vendor' / 'theme.css').write_text(
            '/* keep vendor */\n.vendor {\n    display: block;\n}\n',
            encoding='utf-8',
        )
        (self.static / 'tiny.css').write_text('a{}', encoding='utf-8')

    def app_for(self, build_dir=None, min_size=10):
        app = Flask(
            'static-build-test',
            static_folder=str(self.static),
            static_url_path='/static',
        )
        app.config.update(
            COMPRESS_MIN_SIZE=min_size,
            STATIC_ASSET_BUILD_DIR=str(build_dir or self.build),
        )
        return app

    def read_manifest(self):
        return json.loads((self.build / 'manifest.json').read_text(encoding='utf-8'))

    def test_build_writes_ready_bytes_and_runtime_loads_without_recompressing(self):
        manifest = static_assets.build_static_assets(self.static, self.build, min_size=10)
        self.assertEqual(manifest['schema'], static_assets.STATIC_ASSET_MANIFEST_SCHEMA)
        self.assertEqual(
            set(manifest['assets']),
            {'app.css', 'app.js', 'vendor/theme.css'},
        )
        self.assertFalse((self.static / 'manifest.json').exists())

        for filename, entry in manifest['assets'].items():
            self.assertEqual(
                entry['signature'],
                sha256((self.static / filename).read_bytes()).hexdigest(),
            )
            variants = {}
            for encoding in ('identity', 'br', 'gzip'):
                info = entry['variants'][encoding]
                data = (self.build / info['file']).read_bytes()
                self.assertEqual(sha256(data).hexdigest(), info['etag'])
                variants[encoding] = data
            identity = variants['identity']
            self.assertEqual(entry['version'], sha256(identity).hexdigest()[:16])
            self.assertEqual(brotli.decompress(variants['br']), identity)
            self.assertEqual(gzip.decompress(variants['gzip']), identity)

        self.assertEqual(
            (self.build / manifest['assets']['vendor/theme.css']['variants']['identity']['file']).read_bytes(),
            (self.static / 'vendor' / 'theme.css').read_bytes(),
        )
        minified_css = (self.build / manifest['assets']['app.css']['variants']['identity']['file']).read_bytes()
        self.assertLess(len(minified_css), len(self.css_source.encode('utf-8')))
        self.assertNotIn('tiny.css', manifest['assets'])

        app = self.app_for()
        with mock.patch.object(
            static_assets.brotli, 'compress', side_effect=AssertionError('runtime compressed'),
        ), mock.patch.object(
            static_assets.gzip, 'compress', side_effect=AssertionError('runtime compressed'),
        ), mock.patch.object(
            static_assets.rcssmin, 'cssmin', side_effect=AssertionError('runtime minified'),
        ), mock.patch.object(
            static_assets.rjsmin, 'jsmin', side_effect=AssertionError('runtime minified'),
        ):
            static_assets.prepare_static_assets(app)

        prepared = app.extensions['cards_precompressed']
        self.assertEqual(set(prepared), set(manifest['assets']))
        self.assertEqual(
            prepared['app.css']['identity'][0],
            minified_css,
        )
        self.assertEqual(
            prepared['app.css']['version'],
            manifest['assets']['app.css']['version'],
        )
        with app.test_request_context():
            self.assertEqual(
                static_assets.asset_version('app.css'),
                manifest['assets']['app.css']['version'],
            )

    def test_cli_build_runs_without_cards_app_environment(self):
        environment = dict(os.environ)
        for key in (
            'SECRET_KEY', 'DATABASE_URL', 'APP_ENV', 'FLASK_APP',
            'PASSWORD_RESET_QUEUE_URL',
        ):
            environment.pop(key, None)
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                '--build',
                '--static-dir', str(self.static),
                '--build-dir', str(self.build),
                '--min-size', '10',
            ],
            cwd=str(self.root),
            env=environment,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.build / 'manifest.json').is_file())
        self.assertEqual(
            set(self.read_manifest()['assets']),
            {'app.css', 'app.js', 'vendor/theme.css'},
        )

    def test_missing_build_falls_back_to_startup_compressor(self):
        app = self.app_for()
        static_assets.prepare_static_assets(app)
        prepared = app.extensions['cards_precompressed']
        self.assertIn('app.css', prepared)
        self.assertEqual(
            prepared['app.css']['version'],
            sha256(prepared['app.css']['identity'][0]).hexdigest()[:16],
        )
        self.assertEqual(
            brotli.decompress(prepared['app.css']['br'][0]),
            prepared['app.css']['identity'][0],
        )

    def test_stale_source_or_added_file_falls_back_to_startup_compressor(self):
        manifest = static_assets.build_static_assets(self.static, self.build, min_size=10)
        built_version = manifest['assets']['app.css']['version']
        updated_source = '/* updated */\nbody {\n    color: blue;\n    padding: 1rem;\n}\n'
        (self.static / 'app.css').write_text(updated_source, encoding='utf-8')

        app = self.app_for()
        static_assets.prepare_static_assets(app)
        prepared = app.extensions['cards_precompressed']['app.css']
        self.assertNotEqual(prepared['version'], built_version)
        self.assertEqual(
            prepared['identity'][0],
            rcssmin.cssmin(updated_source).encode('utf-8'),
        )

        static_assets.build_static_assets(self.static, self.build, min_size=10)
        (self.static / 'new.css').write_text('/* new */\n.new { color: green; }\n', encoding='utf-8')
        app = self.app_for()
        static_assets.prepare_static_assets(app)
        self.assertIn('new.css', app.extensions['cards_precompressed'])

    def test_build_survives_timestamp_changes_without_recompressing(self):
        manifest = static_assets.build_static_assets(self.static, self.build, min_size=10)
        # Heroku packaging can rewrite mtimes after the build step.
        for path in self.static.rglob('*'):
            if path.is_file():
                os.utime(path, (1_700_000_000, 1_700_000_000))
        app = self.app_for()
        with mock.patch.object(
            static_assets.brotli, 'compress', side_effect=AssertionError('runtime compressed'),
        ), mock.patch.object(
            static_assets.gzip, 'compress', side_effect=AssertionError('runtime compressed'),
        ), mock.patch.object(
            static_assets.rcssmin, 'cssmin', side_effect=AssertionError('runtime minified'),
        ), mock.patch.object(
            static_assets.rjsmin, 'jsmin', side_effect=AssertionError('runtime minified'),
        ):
            static_assets.prepare_static_assets(app)
        prepared = app.extensions['cards_precompressed']['app.css']
        self.assertEqual(
            prepared['version'],
            manifest['assets']['app.css']['version'],
        )
        stat = (self.static / 'app.css').stat()
        self.assertEqual(
            prepared['signature'],
            (stat.st_size, stat.st_mtime_ns),
        )
        with app.test_request_context():
            self.assertEqual(
                static_assets.asset_version('app.css'),
                manifest['assets']['app.css']['version'],
            )

    def test_same_size_and_mtime_source_change_invalidates_build_at_startup(self):
        manifest = static_assets.build_static_assets(self.static, self.build, min_size=10)
        built_version = manifest['assets']['app.css']['version']
        source_path = self.static / 'app.css'
        original_stat = source_path.stat()
        updated_source = source_path.read_bytes().replace(b'red', b'tan')
        self.assertEqual(len(updated_source), original_stat.st_size)
        source_path.write_bytes(updated_source)
        os.utime(source_path, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
        updated_stat = source_path.stat()
        self.assertEqual(updated_stat.st_size, original_stat.st_size)
        self.assertEqual(updated_stat.st_mtime_ns, original_stat.st_mtime_ns)

        # Startup validation compares raw source bytes instead of stat metadata.
        app = self.app_for()
        static_assets.prepare_static_assets(app)
        prepared = app.extensions['cards_precompressed']['app.css']
        self.assertNotEqual(prepared['version'], built_version)
        self.assertEqual(
            prepared['identity'][0],
            rcssmin.cssmin(updated_source.decode('utf-8')).encode('utf-8'),
        )
        self.assertEqual(
            prepared['signature'],
            (updated_stat.st_size, updated_stat.st_mtime_ns),
        )
        with app.test_request_context(), mock.patch.object(
            Path, 'read_bytes', side_effect=AssertionError('read static source'),
        ):
            self.assertEqual(
                static_assets.asset_version('app.css'),
                prepared['version'],
            )

    def test_repeated_asset_version_uses_size_mtime_cache_without_reads(self):
        manifest = static_assets.build_static_assets(self.static, self.build, min_size=10)
        app = self.app_for()
        static_assets.prepare_static_assets(app)
        with app.test_request_context():
            # Without a prepared entry, the first call hashes once and caches it.
            app.extensions['cards_precompressed'].pop('vendor/theme.css')
            expected_vendor = static_assets.asset_version('vendor/theme.css')
            with mock.patch.object(
                Path, 'read_bytes', side_effect=AssertionError('read static source'),
            ):
                self.assertEqual(
                    static_assets.asset_version('vendor/theme.css'),
                    expected_vendor,
                )
                # Prepared assets also reuse their version without rereading source.
                first = static_assets.asset_version('app.css')
                second = static_assets.asset_version('app.css')
                self.assertEqual(first, manifest['assets']['app.css']['version'])
                self.assertEqual(second, first)

    def test_corrupt_or_incomplete_build_falls_back_to_startup_compressor(self):
        manifest = static_assets.build_static_assets(self.static, self.build, min_size=10)
        br_file = self.build / manifest['assets']['app.css']['variants']['br']['file']
        br_file.write_bytes(b'corrupt')
        app = self.app_for()
        static_assets.prepare_static_assets(app)
        prepared = app.extensions['cards_precompressed']['app.css']
        self.assertNotEqual(prepared['br'][0], b'corrupt')
        self.assertEqual(brotli.decompress(prepared['br'][0]), prepared['identity'][0])

        manifest = static_assets.build_static_assets(self.static, self.build, min_size=10)
        identity_file = self.build / manifest['assets']['app.css']['variants']['identity']['file']
        identity_file.unlink()
        app = self.app_for()
        static_assets.prepare_static_assets(app)
        self.assertIn('app.css', app.extensions['cards_precompressed'])

        (self.build / 'manifest.json').write_text('{invalid json', encoding='utf-8')
        app = self.app_for()
        static_assets.prepare_static_assets(app)
        self.assertIn('app.css', app.extensions['cards_precompressed'])


if __name__ == '__main__':
    unittest.main()
