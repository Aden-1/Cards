# Deployment

This app is set up for production deployment with a release migration step and production-only startup validation.

## Required Config Vars

Set these for both staging and production:

- `APP_ENV=production`
- `SECRET_KEY` as a long random secret
- `DATABASE_URL` pointing at a PostgreSQL database
- `TRUSTED_HOSTS` as a comma-separated list of the app's public hostnames
- `RATELIMIT_STORAGE_URI` as a shared `redis://` or `rediss://` URL
- `TRUST_PROXY_HOPS=1` when deployed behind Heroku's router (use `0` for a direct deployment)
- `PUBLIC_REGISTRATION_ENABLED=false` for the initial production rollout
- `MAX_CONTENT_LENGTH=2097152` to bound JSON/form/import request bodies
- `SESSION_LIFETIME_DAYS=7` unless a different authenticated-session policy is chosen
- `MAIL_SERVER`, `MAIL_PORT`, and `MAIL_DEFAULT_SENDER` so password reset emails can be delivered
- `PASSWORD_RESET_QUEUE_URL` as a `redis://` or `rediss://` URL for RQ (it may use the same Redis service as `RATELIMIT_STORAGE_URI`)
- `PASSWORD_RESET_URL_BASE` as the public `/reset-password` URL base (required with email in production)

Recommended connection/runtime settings:

- `WEB_CONCURRENCY=1` and `WEB_THREADS=4` allow overlapping requests while sharing one worker’s database pools. Set `WEB_THREADS=1` to return to synchronous handling.
- `PUBLIC_READ_POOL=true` enables up to `PUBLIC_READ_POOL_SIZE` persistent read-only PostgreSQL connections per web process for independent public reads. The default is four persistent connections with no overflow: local four-thread read measurements use all four sockets, and keeping them persistent avoids repeated TLS handshakes on overflow connections. Set it to `false` to use the regular session for all requests. The regular pool still validates connections before reuse.
- Without explicit `DB_POOL_SIZE` or `DB_MAX_OVERFLOW`, the ORM pool defaults to four persistent connections plus one overflow, and `PUBLIC_READ_POOL_SIZE` defaults to four: a nine-connection ceiling per web process. If either `DB_POOL_SIZE` or `DB_MAX_OVERFLOW` is already set explicitly, the unset ORM default stays legacy 5-plus-2 and `PUBLIC_READ_POOL_SIZE` defaults to legacy two unless it is set explicitly. Existing explicit pool settings are always respected.
- Budget up to `DB_POOL_SIZE + DB_MAX_OVERFLOW + PUBLIC_READ_POOL_SIZE` connections per web process, plus capacity for background jobs, releases and overlapping restarts. Pool sizes are ceilings. Connections open on demand.
- `GUNICORN_TIMEOUT=25`
- `GUNICORN_GRACEFUL_TIMEOUT=25`
- `DB_POOL_SIZE=4`
- `DB_MAX_OVERFLOW=1`
- `PUBLIC_READ_POOL_SIZE=4`
- `DB_POOL_TIMEOUT=10`
- `DB_POOL_RECYCLE=1800`
- `MAIL_USE_TLS=true`
- `PASSWORD_RESET_TOKEN_MAX_AGE_SECONDS=3600`
- `PASSWORD_RESET_QUEUE_TIMEOUT_SECONDS=2`
- `PASSWORD_RESET_DELIVERY_TIMEOUT_SECONDS=10`
- `QUIZ_ATTEMPT_MAX_AGE_SECONDS=7200`
- `MAX_ACTIVE_QUIZ_ATTEMPTS=5`
- `MAX_QUIZ_QUESTIONS=50`

Production startup requires PostgreSQL and normalizes URLs to the Psycopg 3 driver.
It adds `sslmode=require` when absent and rejects duplicate or weaker modes.
Use [`sslmode=verify-full`](https://www.postgresql.org/docs/current/libpq-connect.html#LIBPQ-CONNECT-SSLMODE)
when your provider supplies a trusted CA and matching hostname.
Production startup also fails when `TRUSTED_HOSTS` is absent so untrusted host headers cannot influence redirects or generated URLs.

## Release Flow

Both Heroku apps use the public [Aiven CA certificate](../aiven-ca.pem) at
`/app/aiven-ca.pem` to verify PostgreSQL connections. Include it in both
deployment packages. When Aiven rotates the project CA, update this file
and verify the connection before deploying. Keep passwords, connection
URLs and private keys out of Git.

The website uses the root [Procfile](../Procfile). Its release step runs migrations before Gunicorn starts.

```text
release: python -m flask db upgrade
web: gunicorn 'app:start_web()' ...
```

For `cards-background-worker`, copy [Procfile.worker](../Procfile.worker) to
`Procfile` at the root of the worker deployment package only. Heroku reads
that filename on deploy. Keep the website's root file unchanged.

```text
worker: python -m password_reset_worker
```

`app:start_web()` publishes new [repository samples](../samples/README.md)
before returning the WSGI application. The plain `app:app` export skips publication.
The background worker builds its own application context without web startup probes.

## Password-Reset Worker

Run one or more worker processes in every environment where password recovery is enabled. The worker uses the same Redis service as rate limiting by default, but `PASSWORD_RESET_QUEUE_URL` can point to a dedicated Redis database. It must use `--with-scheduler` so the 30-second, 2-minute, and 5-minute retries execute.

```powershell
python -m password_reset_worker
```

The queue stores only a keyed recovery-email digest and a random monitoring correlation ID; it never stores an email address or reset token. The worker performs the account lookup and generates the signed reset token immediately before delivery. SMTP socket operations use the bounded `PASSWORD_RESET_DELIVERY_TIMEOUT_SECONDS` value (1-30 seconds). Jobs retry after 30 seconds, 2 minutes, and 5 minutes, then remain retained for 24 hours for monitoring and recovery.

## Staging

Use a separate staging app and database from production.

Staging should be used to verify:

- release migrations
- HTTPS session behavior
- registration-disabled launch posture
- `/healthz` and `/readyz`
- search index rebuilds
- login, registration, deck creation, sharing, and quiz flows

## Health Endpoints

- `/healthz` returns process liveness
- `/readyz` performs a database `SELECT 1` readiness check

These are intended for router, uptime, and monitoring integration.

## Logging

Application logs are emitted to stdout in structured JSON-friendly lines so they can be consumed by your platform log pipeline and error monitoring.

## Remaining External Work

These steps still need to be performed in your hosting platform:

1. Provision separate staging and production apps, each with its own PostgreSQL database.
2. Set config vars in the platform dashboard or CLI. Never put production values in `.env.example`, GitHub Actions, or committed files.
3. Enable HTTPS for custom domains and verify all user traffic is encrypted.
4. Confirm the release phase successfully runs `python -m flask db upgrade`, including the PostgreSQL search indexes and `quiz_attempt` table.
5. Schedule database backups, choose retention, and complete a restore drill into staging before accepting user data.
6. Attach a log drain and exception/alert monitoring, then point uptime checks at `/healthz` and `/readyz`.
7. Run `python -m flask provision-admin --username <name> --email <email>` in the production environment while registration is disabled.
8. Perform the production smoke checklist and explicitly decide when to set `PUBLIC_REGISTRATION_ENABLED=true`.
9. Rehearse launch and rollback procedures from [docs/OPERATIONS.md](C:/Users/adent/PycharmProjects/Cards/docs/OPERATIONS.md:1).

## Shared Abuse Protection

Production startup requires `RATELIMIT_STORAGE_URI` with a Redis scheme and verifies that the shared store is reachable before serving traffic. Flask-Limiter stores bounded fixed-window counters in Redis, which shares limits across web workers and expires keys when their windows end. Configure `RATELIMIT_KEY_PREFIX` when Redis is shared with another application, and configure individual `RATE_LIMIT_*` variables to tune the endpoint policies without a code change. Each value must be one expression between 1 and 10,000 requests over a 1-second to 24-hour window.

The application trusts forwarded headers only when `TRUST_PROXY_HOPS` explicitly names the number of directly-connected trusted proxy hops (`1` on Heroku). At `0`, forwarded headers are ignored and the socket peer is used. Keep this setting aligned with the deployment topology; do not expose the app directly behind untrusted clients that can inject forwarded headers.
