# Outage Intake: one service, deployable to AWS or Azure

[![ci](https://github.com/Michaelhoang8/outage-intake-multicloud/actions/workflows/ci.yml/badge.svg)](https://github.com/Michaelhoang8/outage-intake-multicloud/actions/workflows/ci.yml)

Customers report power outages through a REST API. Reports are stored in PostgreSQL, published to a
message queue through a transactional outbox, and grouped by a worker into **incidents**: reports from
the same postal area (forward sortation area, e.g. `T2P`) within 30 minutes of each other become one incident.

The same container image runs on **Amazon EKS with SQS** or **Azure AKS with Service Bus**. Terraform
provisions each cloud, Kubernetes manifests deploy the workloads, and GitHub Actions tests all of it,
including a full end-to-end run on a local Kubernetes cluster.

```mermaid
flowchart LR
  client([Customer app]) -->|POST /reports| api[api<br/>FastAPI]
  api -->|report + outbox row,<br/>one transaction| pg[(PostgreSQL)]
  relay[relay] -->|claim unpublished rows| pg
  relay -->|send| q{{Queue<br/>SQS or Service Bus}}
  q -->|receive| worker[worker x2]
  worker -->|group into incident| pg
  q -. after 5 failed deliveries .-> dlq{{Dead-letter queue}}
  dlq -. alarm .-> oncall([On-call])
```

## Why it is built this way

| Concern | Decision |
|---|---|
| A report must never be lost between the database and the queue | **Transactional outbox**: the report and its outbox row commit together; a relay publishes afterwards |
| Clients retry on timeouts | **Idempotency-Key** header: same key and body returns the original report; same key, different body is a 409 |
| Queues deliver at least once | The worker is **idempotent per report**; a redelivered message changes nothing |
| Two workers could open twin incidents for the same area | A **per-area PostgreSQL advisory lock** serialises grouping (tested with 4 concurrent workers) |
| Poison messages | Never acknowledged; after 5 deliveries the queue moves them to a **dead-letter queue**, which raises an alarm |
| Least privilege | **One cloud identity per workload**: the API has no queue access at all, the relay can only send, the worker can only receive. No access keys or connection strings: **IRSA** on AWS, **Entra Workload ID** on Azure |
| Secrets | Database credentials generated into **Secrets Manager / Key Vault**, synced into a Kubernetes Secret by a script that never prints them |
| Operability | Prometheus metrics, alert rules and a Grafana dashboard; CloudWatch / Azure Monitor alarms on the queues; a [runbook](docs/RUNBOOK.md) for every alert |

More detail in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Built for a real job posting

This project targets **IBM's Associate Cloud Engineer (September 2026 – Calgary)** posting, job ID 124549:
an entry-level role supporting delivery across AWS, Azure and Google Cloud.

| The posting asks for | Where it is in this repo |
|---|---|
| Hands-on work with two or more cloud platforms | `infra/aws` (SQS, IAM/IRSA, ECR, Secrets Manager, KMS, CloudWatch, SNS) and `infra/azure` (Service Bus, managed identities, ACR, Key Vault, Azure Monitor, Log Analytics) |
| Infrastructure as code, Terraform preferred | Both clouds in Terraform; validated, linted, and the AWS stack applied and destroyed in CI |
| Docker and Kubernetes | One hardened image; Kustomize base with `local`, `aws` and `azure` overlays; end-to-end test on kind |
| CI/CD with GitHub Actions | [`.github/workflows/ci.yml`](.github/workflows/ci.yml): tests, Terraform, schema validation, security scans, e2e |
| Cloud-native concepts: microservices, REST, scalable design | Separate api / relay / worker deployments scaling independently, REST API, queue-based decoupling |
| Monitoring (Prometheus, Grafana, ...) | `/metrics` on every component, [`monitoring/alerts.yml`](monitoring/alerts.yml), [`monitoring/grafana-dashboard.json`](monitoring/grafana-dashboard.json) |
| IAM, least privilege, secrets management | Per-workload roles scoped to one queue; Key Vault/Secrets Manager; queue policy denies non-TLS access |
| SQL and messaging (Kafka, Service Bus, SQS, SNS) | PostgreSQL with plain, reviewable SQL; SQS and Service Bus behind one interface; SNS for alarms |
| Python, Bash | Python service; Bash deployment scripts (shellcheck-clean) |
| Incident management, operational runbooks | [docs/RUNBOOK.md](docs/RUNBOOK.md), linked from every alarm |
| Troubleshooting | `/readyz` dependency checks, structured JSON logs, failure diagnostics dumped automatically when the e2e test fails |

## Run it

**Tests** (needs Python 3.11+ and a PostgreSQL server):

```sh
pip install -e ".[dev]"
DATABASE_URL=postgresql://postgres:postgres@localhost:5432/postgres pytest -v
```

The SQS tests start an in-process [moto](https://github.com/getmoto/moto) server, so no AWS account is needed.

**Whole system on Kubernetes** (needs Docker, [kind](https://kind.sigs.k8s.io/) and kubectl):

```sh
scripts/e2e-kind.sh
```

This builds the images, deploys PostgreSQL, an SQS emulator, the migration job, the API, the relay and
two workers, submits reports, waits for them to be grouped, and checks that a poison message reaches the
dead-letter queue.

## Deploy to a cloud

Both clouds expect an existing Kubernetes cluster (EKS or AKS with workload identity enabled) and a
PostgreSQL database; this repository provisions everything the service itself needs around them.

**AWS**

```sh
cd infra/aws && cp terraform.tfvars.example terraform.tfvars   # fill in your EKS OIDC provider
terraform init && terraform apply
cd ../..
docker build -t "$(terraform -chdir=infra/aws output -raw ecr_repository_url):v1" . && docker push ...
DB_HOST=<rds-endpoint> scripts/sync-secret-aws.sh
scripts/render-overlay.sh aws v1 && kubectl apply -k deploy/k8s/overlays/.rendered-aws
```

**Azure**

```sh
cd infra/azure && cp terraform.tfvars.example terraform.tfvars  # subscription, AKS OIDC issuer, your IP
terraform init && terraform apply
cd ../..
az acr build -r <acr-name> -t outage-intake:v1 .
DB_HOST=<server>.postgres.database.azure.com scripts/sync-secret-azure.sh
scripts/render-overlay.sh azure v1 && kubectl apply -k deploy/k8s/overlays/.rendered-azure
```

## What has and has not been verified

The application, the SQS path, the AWS Terraform and the Kubernetes deployment are exercised by tests.
**Nothing here has been deployed to a live AWS or Azure account**, and the Service Bus adapter has not run
against a real namespace. [docs/VERIFICATION.md](docs/VERIFICATION.md) lists exactly what was checked and how.

## API

| Method | Path | |
|---|---|---|
| `POST` | `/reports` | Submit a report. Header `Idempotency-Key` (8-100 chars) required. 201 created, 200 replay, 409 key reused with a different body, 422 invalid |
| `GET` | `/reports/{id}` | Report with status `pending_publish`, `queued` or `grouped` and its incident |
| `GET` | `/incidents?status=open` | Incidents, newest activity first |
| `GET` | `/healthz`, `/readyz`, `/metrics` | Liveness, readiness (database check), Prometheus metrics |

```json
POST /reports
Idempotency-Key: 5f0c1f9e-app-retry-1
{"account_id": "ACCT-1001", "postal_code": "T2P 1J9",
 "description": "Power out on the whole block", "reported_at": "2026-12-08T17:42:00-07:00"}
```

Only Alberta postal codes (`T`) are accepted; `reported_at` must carry a timezone and be within the last two days.

## Layout

```
src/outage/          api, relay, worker, queue adapters (SQS, Service Bus), SQL schema
tests/               33 tests against real PostgreSQL; SQS tests via moto
infra/aws/           Terraform: SQS + DLQ, IRSA roles, ECR, Secrets Manager, KMS, CloudWatch alarms, SNS
infra/azure/         Terraform: Service Bus, managed identities + federation, ACR, Key Vault, Azure Monitor
deploy/k8s/          Kustomize base + local (kind), aws (EKS) and azure (AKS) overlays
monitoring/          Prometheus alert rules, Grafana dashboard
scripts/             kind e2e test, smoke test, overlay rendering, secret sync
docs/                architecture, runbook, verification record
```

## License

MIT
