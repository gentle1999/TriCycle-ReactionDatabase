# Deployment and Configuration

[中文](../deployment-configuration.md) | [Documentation index](README.md)

## Optional TS endpoint compatibility fallback

`TRICYCLE_TS_ENDPOINT_OPENBABEL_FALLBACK=false` keeps strict MolOP endpoints only.
When enabled, each valid strict side is retained; a missing or invalid side is rebuilt
with Open Babel from imaginary-mode coordinates at absolute ratio=1, without optimization.
Set the same value for the API and upload worker and restart them. Existing records are not reparsed.

Fallback endpoint provenance includes `validation_status=unverified`,
`strict_validation_passed=false`, method, version, displacement ratio and strict failure reason.
Frame details display a warning. Charge allocation, metal spin and reaction validity are not
validated. Source charge/multiplicity are retained; graph formal charge and agreement are recorded
separately. Invalid source modes or failed reconstruction/downstream processing still fail.
Only explicitly unverified fallback results may bypass reaction graph formal-charge conservation;
strict reactions still require it. Element/isotope conservation is always checked.
The query API exposes complete evidence as JSON text in `provenance_json`.

Reaction lists, mapping cards and details show an orange unverified compatibility warning.
The catalog supports all, any fallback, single-side, dual-side and no recorded fallback filters.
Logical and mapped reaction queries expose boolean `has_compatibility_endpoints`,
`has_single_endpoint_fallback`, and `has_dual_endpoint_fallback` parameters; logical advanced
expressions also accept these fields with AND/OR/negation. Dual-side means both sides of the
same inference. Mixed strict and fallback sources retain the warning; single/dual filters can
overlap across different source files. No recorded fallback does not imply strict validation.
Labels use current linked inference evidence, requiring neither reparsing nor a schema migration.
Filtering is performed before server-side pagination.

## Deployment Boundary

The application supports single-host and multi-host production deployments.
PostgreSQL/RDKit, RustFS/S3, Redis, OIDC, SMTP, and API processes can run on
different hosts behind stable endpoints.

```text
Browser -> EDGE (TLS, frontend, API upstream) -> API nodes
       -> PostgreSQL/RDKit writer, RustFS/S3 HTTPS, Redis TLS, OIDC, SMTP

Scheduler and local import CLI -> the same database, object-store, and Redis endpoints
```

The root `compose.yaml` is a single-host development/acceptance stack. Do not
run it unchanged on a compute host that should use remote data services: it
would create a competing local PostgreSQL/RustFS pair. Use `compose.data.yaml`
for the data host and the `compose.compute.yaml` overlay for a compute/API host,
or equivalent separate production stacks.

For MolOP, upload-worker, PostgreSQL, and RustFS throughput settings on a dedicated
compute host, see [High-performance import configuration](performance-tuning.md).

Expose only a same-origin HTTPS edge. Do not publish PostgreSQL, RustFS Console,
Keycloak administration, or internal API ports. HTTP only redirects to HTTPS;
Caddy proxies API, health, OpenAPI, GraphQL, MCP, and NexusX routes.

## Required Configuration

The complete variable list, code defaults, and validation bounds are in the
[environment variable reference](environment-variables.md).

Prepare stable endpoints and credentials for public DNS/TLS, PostgreSQL with
RDKit and `sslmode=verify-full`, private HTTPS RustFS/S3, writable TLS Redis,
OIDC issuer/audience/JWKS/client, SMTP STARTTLS, bootstrap administrator, and
backup/monitoring/timer infrastructure. Inject secrets through the deployment
platform or a password manager, never through Git.

Production starts fail closed. It requires OIDC authentication, a non-default
session secret, secure cookies, verified database and object-store TLS, a
positive bounded MolOP worker count, and production bootstrap values. Use the
matching `TRICYCLE_*_CA_BUNDLE` settings when internal services use a private CA.

With `compose.public.yaml`, copy Caddy's
`/data/caddy/pki/authorities/local/root.crt` to a persistent host file and set
`TRICYCLE_CADDY_ROOT_CERT_PATH` in `.env` to that absolute path. Keep the
container's `TRICYCLE_OIDC_CA_BUNDLE` at
`/etc/reaction-database/ca/caddy-root.crt`. Check that the bind source is a
readable regular file before startup; Docker may create a directory at a missing
source path, which breaks login.

`TRICYCLE_OIDC_ISSUER` must exactly equal the issuer in OIDC discovery, including
scheme, host, path, and slash convention. The error `OIDC discovery issuer does
not match configuration` is fixed by aligning the configured issuer and identity
provider, not by proxy rewriting. The bundled Keycloak service is `start-dev`
only; production needs a supported, TLS-protected OIDC provider with independent
database, signing-key, and backup management.

## Startup

Host development uses `make dev`. For the packaged local Compose stack:

```bash
cp .env.example .env
make stack-up
curl --insecure https://localhost/health/ready
```

For a compute host attached to remote data services:

```bash
docker compose -f compose.yaml -f compose.compute.yaml config --quiet
docker compose -f compose.yaml -f compose.compute.yaml up -d --build --wait
```

`VITE_*` values are frontend build inputs. Rebuild after changing them and keep
`VITE_API_BASE_URL` empty for ordinary same-origin production operation. The host
local-import CLI uses the same verified PostgreSQL/RustFS endpoints as the API;
it does not start a HTTP uploader.

### Build mirrors

The images default to digest-pinned official Python, Node, and Nginx base images,
plus the official PyPI, npm, and Debian repositories. Build-only variables can
replace any of these sources without changing runtime API, RustFS, or PostgreSQL
endpoints. For example, to use ZJU's PyPI and Debian main mirrors:

```bash
TRICYCLE_PYPI_INDEX_URL=https://mirrors.zju.edu.cn/pypi/web/simple \
TRICYCLE_DEBIAN_MIRROR=https://mirrors.zju.edu.cn/debian \
docker compose -f compose.yaml -f compose.compute.yaml build --pull=false api frontend
```

The same variables can be stored in `.env` and then used by the normal Compose
or `make stack-build` commands:

| Variable | Default | Use |
| --- | --- | --- |
| `TRICYCLE_PYPI_INDEX_URL` | `https://pypi.org/simple` | uv and Python dependencies in the API builder |
| `TRICYCLE_DEBIAN_MIRROR` | `https://deb.debian.org/debian` | Debian main repository in the API runtime |
| `TRICYCLE_DEBIAN_SECURITY_MIRROR` | `https://security.debian.org/debian-security` | Security repository; official by default |
| `TRICYCLE_NPM_REGISTRY` | `https://registry.npmjs.org` | npm dependencies in the frontend builder |
| `TRICYCLE_PYTHON_BASE_IMAGE` | pinned official Python image | Complete API builder/runtime base-image reference |
| `TRICYCLE_NODE_BASE_IMAGE` | pinned official Node image | Complete frontend builder base-image reference |
| `TRICYCLE_NGINX_BASE_IMAGE` | pinned official Nginx image | Complete frontend runtime base-image reference |

Base-image overrides should remain compatible, complete references with a digest,
such as an internally cached `python:3.12-slim-bookworm@sha256:...`. Keep Debian
security updates on the official source unless the mirror's freshness is known;
the npm registry is configured independently rather than assuming that ZJU hosts
one.

## Capacity and Parsing

`TRICYCLE_MOLOP_BATCH_N_JOBS` is the shared worker parser-pool admission limit.
Bound OpenMP/BLAS pools separately with `OMP_NUM_THREADS`,
`OPENBLAS_NUM_THREADS`, and `MKL_NUM_THREADS`. The local import candidate
window only bounds RustFS staging and fingerprint buffering. The parse timeout
has a 60-second base for the first 10 MiB; each additional 10 MiB adds 1.5 times
that base by default (so a 20 MiB file gets 150 seconds). Gzip inputs use their
uncompressed-size trailer when available. A timeout advances only that worker
to the next queued file. `-1` uses all CPU cores visible to the single
upload-worker; use a positive value only when CPU must be reserved for another
workload.

After RustFS staging, browser, remote, and legacy pending-ingestion imports use
the same continuous worker path. The worker claims small pages and feeds a
shared dispatcher; `TRICYCLE_UPLOAD_WORKER_PREFETCH_FILES=0` derives a bounded
prefetch limit from the MolOP process count. It only reads/verifies existing
RustFS objects before delegating to the shared MolOP process pool and single
persistence consumer. It does not upload the object again or add a parser per
request. `TRICYCLE_UPLOAD_MAX_CONCURRENCY` limits RustFS reads,
`TRICYCLE_UPLOAD_WORKER_CONCURRENCY` is retained for pending-ingestion
recovery, and `TRICYCLE_MOLOP_BATCH_N_JOBS` is the shared parser-pool process
count. The client `UploadBatch` is only a queue/progress boundary, not a
persistence boundary: one-file submissions for the same project/user enter the
same persistence microbatch. The consumer commits 16 completed files or 256
parsed frames per microbatch by default; tune the file and frame boundaries with
`TRICYCLE_UPLOAD_WORKER_PERSISTENCE_BATCH_FILES` and
`TRICYCLE_UPLOAD_WORKER_PERSISTENCE_FRAME_LIMIT`. A temporarily empty result queue only triggers
preload persistence, while an idle MolOP pool causes the tail microbatch to be
committed. Project write groups are serialized, and these boundaries do not
change the parser-pool target or open one persistence session per upload.
These controls must not be multiplied. The unified persistence path completes
topology-DAG construction, concrete/logical membership, and reverse
reconciliation before it enqueues profile refresh work; it no longer enters
the previous legacy bulk bypass.

Run the independent `profile-refresh-worker` to consume the durable profile queue.
It also audits all mapped reactions in ID-ordered pages, including when the queue
is empty. `TRICYCLE_PROFILE_REFRESH_WORKER_AUDIT_BATCH_SIZE` defaults to 256.
After a complete sweep the next audit waits 300 seconds by default. Set
`TRICYCLE_PROFILE_REFRESH_WORKER_AUDIT_PAUSE_SECONDS=0` to disable this pause.
Queued jobs continue on their usual polling schedule throughout the pause.
Canonical-equivalent legacy topology references, unmaterialized generations, and
outdated policy versions recover missing queue entries. Each iteration processes
at most four refresh microbatches (32 reactions each by default), then waits for
the poll interval (2 seconds by default), so continuous imports cannot starve the
audit. Logs report completed audit cycles, recovered jobs, and retry failures.
Audit failures retain the cursor and do not block existing queue consumption.
References and profiles update in the same refresh transaction. Empty queues
alone do not prove reference consistency; null energies caused only by incomplete
sources do not trigger repeated refreshes.

The independent `topology-retirement-worker` starts after bootstrap. Its standalone command
is `tricycle-topology-retirement-worker`. By default it checks 512 project topologies in ID
order every two seconds, skipping records created less than 60 seconds ago. It sets
`molecular_topology.retired_at` only if there are no visible geometries and no reaction links.
Nonthermal geometries, logical and mapped participants, concrete memberships, successful
TS inference endpoints and path node bindings all keep a topology active. Retirement hides
the catalog entry and detail while preserving its ID and history. Adding evidence restores
visibility in the same transaction. See the [worker settings](environment/ingestion-workers.md)
for the batch size, polling interval and grace period.

**Connection limits and worker progress**

Compose caps each API process at 36 pool connections, the upload process at 32
and each maintenance process at 3. Configure these with
`TRICYCLE_API_DATABASE_CONNECTION_BUDGET`, `TRICYCLE_UPLOAD_DATABASE_CONNECTION_BUDGET`
and `TRICYCLE_MAINTENANCE_DATABASE_CONNECTION_BUDGET`. Each pool uses the smaller
of its role budget and the sum of `TRICYCLE_DATABASE_POOL_SIZE` and
`TRICYCLE_DATABASE_MAX_OVERFLOW`. One API, one upload process and three
maintenance processes have a combined ceiling of 77. Account for each
additional process or replica and reserve connections for administration,
migrations and other clients.

All four workers publish a container-local timestamp after a successful poll
or progress on a task. Probes read it without connecting to PostgreSQL. The
default thresholds are 90 seconds idle and 300 seconds busy, extended for long
poll intervals. An unhealthy probe is diagnostic and leaves work running.
Check tasks, locks and logs before deciding to restart. Internal metrics
`tricycle_worker_queue_rows` and `tricycle_worker_queue_oldest_wait_seconds`
cover upload, profile and UniTS queues. Use cursor progress and full-cycle logs
for topology audits. `tricycle_database_service_connections` groups database
connections by service.

This model recommends exactly one `upload-worker` instance in production: it is
the boundary for the shared MolOP process pool and the single active persistence
consumer. API nodes may scale horizontally, but upload-worker should not be
scaled horizontally. Multiple worker replicas create independent parser pools
and persistence consumers, changing the serial project/user-group and resource
limit semantics described here.

Scale API capacity through separate nodes behind Caddy and shared Redis rate
limiting. Do not use multiple Uvicorn workers on one metrics listener without a
Prometheus multiprocess design.

## Release Order

1. Verify PostgreSQL/RDKit and the private RustFS bucket.
2. Set production secrets plus TLS/CA configuration.
3. Run `uv run alembic upgrade head`.
4. Run `uv run tricycle-bootstrap --mode production`.
5. Start API, the durable upload worker, frontend/edge, and schedulers as separate processes.
6. Exercise real OIDC login/logout, invitation, artifact upload/download, and recovery.

```bash
curl -fsS https://<app-host>/health/live
curl -fsS https://<app-host>/health/ready
uv run alembic current
uv run alembic check
caddy validate --config infra/caddy/Caddyfile --adapter caddyfile
```

Run `tricycle-deployment-smoke` from every API node and archive its redacted JSON
with the acceptance record. It complements, but does not replace, real user-flow
and failover checks.
