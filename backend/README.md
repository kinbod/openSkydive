# openSkydive testing backend

Minimal FastAPI service that stores AI testing runs, case results, findings and evidence artifacts.
It uses PostgreSQL for metadata and S3-compatible object storage (MinIO in the bundled compose file).

## Run with Docker Compose

```bash
docker compose up --build
```

The service listens on `http://127.0.0.1:8080`. On first start, `OPENSKYDIVE_BACKEND_BOOTSTRAP_TOKEN`
creates the `default` project; change the compose file values before any shared or public deployment.

Create another project and print its token once:

```bash
docker compose exec backend openskydive-backend-manage create-project --id my-project
```

## Local development (no containers)

Set `OPENSKYDIVE_BACKEND_STORAGE=local` to store artifacts in a folder and point
`OPENSKYDIVE_BACKEND_DATABASE_URL` at PostgreSQL (or a local SQLite URL for tests):

```bash
uv pip install -e "backend[dev]"
OPENSKYDIVE_BACKEND_STORAGE=local openskydive-backend
```

Environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `OPENSKYDIVE_BACKEND_DATABASE_URL` | PostgreSQL local URL | SQLAlchemy URL, e.g. `postgresql+psycopg://user:pass@host/db` |
| `OPENSKYDIVE_BACKEND_STORAGE` | `s3` | `s3` or `local` |
| `OPENSKYDIVE_BACKEND_LOCAL_DIR` | `./data/artifacts` | Artifact folder when `STORAGE=local` |
| `OPENSKYDIVE_BACKEND_S3_ENDPOINT` | unset | S3-compatible endpoint, e.g. `http://minio:9000` |
| `OPENSKYDIVE_BACKEND_S3_BUCKET` | `openskydive-artifacts` | Bucket name |
| `OPENSKYDIVE_BACKEND_S3_ACCESS_KEY` / `..._SECRET_KEY` | unset | S3 credentials |
| `OPENSKYDIVE_BACKEND_S3_REGION` | `us-east-1` | S3 region |
| `OPENSKYDIVE_BACKEND_S3_PREFIX` | `openskydive` | Key prefix in the bucket |
| `OPENSKYDIVE_BACKEND_MAX_ARTIFACT_BYTES` | 50 MiB | Per-artifact upload limit |
| `OPENSKYDIVE_BACKEND_BOOTSTRAP_TOKEN` | unset | Creates the default project/token when set |
| `OPENSKYDIVE_BACKEND_BOOTSTRAP_PROJECT` | `default` | Project id for the bootstrap token |

Tables are created with `create_all` on start; there are no migrations. A database made before a column was
added needs the column by hand, for example for `runs.element_coverage`:

```sql
ALTER TABLE runs ADD COLUMN element_coverage JSON NOT NULL DEFAULT '[]';
```

## API

All `/api/v1/runs*` endpoints require `Authorization: Bearer <project token>`.

- `GET /api/v1/health`
- `PUT /api/v1/runs/{run_id}` — idempotently store/replace a full run report JSON
  (`mode`: `cases` | `explore` | `mixed`; nested `cases`, `steps` with `assertions`, `findings`, `artifacts`;
  `coverage` (pages visited) and `element_coverage` (per page: controls shown, operated and never touched)).
- `PUT /api/v1/runs/{run_id}/artifacts/{artifact_id}` — upload raw artifact bytes; headers
  `Content-Type`, `X-Artifact-Kind`, `X-Artifact-Filename`, optional `X-Artifact-Sha256`,
  `X-Step-Key`, `X-Finding-Key`. Uploading the same artifact again is safe.
- `GET /api/v1/runs` — list runs for the token's project (`limit`, `offset`, `mode`, optional status filter).
- `GET /api/v1/runs/{run_id}` — full run detail with cases, steps/assertions, findings, `element_coverage`
  and artifact URLs.
- `GET /api/v1/runs/{run_id}/artifacts/{artifact_id}` — download an uploaded artifact.
- `GET /` — small token-based page to list runs and inspect their JSON.

## Tests

```bash
uv run --project backend --extra dev pytest -q backend/tests
```

The tests use a SQLite file and a local artifact folder; no PostgreSQL, S3 or model is needed.
