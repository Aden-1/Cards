release: python -m flask db upgrade
web: gunicorn 'app:start_web()' --workers=${WEB_CONCURRENCY:-1} --threads=${WEB_THREADS:-4} --timeout=${GUNICORN_TIMEOUT:-25} --graceful-timeout=${GUNICORN_GRACEFUL_TIMEOUT:-25} --log-file=- --access-logfile=- --access-logformat '%(m)s %(s)s %(B)s %(D)s'
