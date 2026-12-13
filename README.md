<p align="center">
  <img src="docs/media/banner.png" alt="Gridwatch: customers report power outages, Gridwatch groups them into outages live" width="100%">
</p>

<p align="center">
  <a href="https://github.com/Michaelhoang8/outage-intake-multicloud/actions/workflows/ci.yml"><img src="https://github.com/Michaelhoang8/outage-intake-multicloud/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
  <img src="https://img.shields.io/badge/AWS-SQS%20%7C%20IAM%20%7C%20KMS-ff9900" alt="AWS">
  <img src="https://img.shields.io/badge/Azure-Service%20Bus%20%7C%20Key%20Vault-0078d4" alt="Azure">
  <img src="https://img.shields.io/badge/Terraform-IaC-7b42bc?logo=terraform&logoColor=white" alt="Terraform">
  <img src="https://img.shields.io/badge/Kubernetes-kind%20e2e-326ce5?logo=kubernetes&logoColor=white" alt="Kubernetes">
</p>

**When the power goes out, dozens of customers report it within minutes. Gridwatch collects those
reports and automatically groups them into outages, so a dispatcher sees "one major outage downtown,
7 reports" instead of 7 separate tickets.** It is built to run on either of the two biggest cloud
platforms, Amazon Web Services (AWS) or Microsoft Azure.

<p align="center">
  <img src="docs/media/dashboard-demo.webp" alt="Gridwatch dispatcher dashboard: Calgary area tiles light up and pulse as outage reports arrive" width="100%">
</p>

<p align="center"><sub>
The live dispatcher dashboard while sample reports arrive. Calgary area tiles light up amber, orange, then red
as reports pile in; each report slides into the feed, shows "Sorting", and is added to an outage a moment later.
Recorded from the real app running locally ·
<a href="docs/media/dashboard-demo.mp4">MP4 version</a> · <a href="docs/media/dashboard.png">full-size screenshot</a>
</sub></p>

## In plain English

1. **A customer reports an outage** from an app or website. The service saves every report safely,
   even if part of the system fails at that moment, and ignores accidental double-submits.
2. **Reports are sorted automatically.** Reports from the same postal area (the first three characters
   of a postal code, like `T2P` for downtown Calgary) within 30 minutes of each other become one outage.
3. **Dispatchers see the big picture** on a live dashboard: a map of Calgary areas that glows where the
   power is out, how severe each outage is, and every report as it arrives.
4. **If something goes wrong, someone is alerted.** Alarms and a step-by-step [runbook](docs/RUNBOOK.md)
   tell the on-call person what to check.
5. **The whole cloud setup is written as code**, so it is rebuilt the same way every time instead of
   being clicked together by hand.

It is tested automatically on GitHub's servers and against cloud emulators; it is not running on a
paid AWS or Azure account. Details in [what has and has not been verified](docs/VERIFICATION.md).

## Skills this project demonstrates

| | |
|---|---|
| **Cloud platforms** | AWS and Azure, each with its own message queue, security identities, secret storage and alarms |
| **Infrastructure as code** | Terraform for both clouds, checked and test-deployed automatically |
| **Containers and Kubernetes** | Docker image and Kubernetes setup, deployed to a temporary Kubernetes cluster on every change |
| **CI/CD** | GitHub Actions runs tests, security scans and a full deployment test on every push |
| **Security** | Each component gets only the access it needs; no passwords or access keys stored in code |
| **Monitoring and on-call** | Metrics, alerts, a Grafana dashboard and a runbook for every alert |
| **Software engineering** | Python API, PostgreSQL, 34 automated tests |
| **Front end** | Animated live dashboard in plain HTML, CSS and JavaScript (no frameworks), with a schematic area map drawn in SVG |

## Proof it runs on Kubernetes

Every push builds the containers, starts a Kubernetes cluster on GitHub's servers, deploys everything,
sends test reports through it, and checks the results. Excerpt from a real run
([all runs](https://github.com/Michaelhoang8/outage-intake-multicloud/actions)):

<img src="docs/media/kubernetes-e2e-ci.png" alt="GitHub Actions log: Kubernetes deployment rolled out, smoke test and dead-letter test passed" width="720">

---

## Safe releases: GitOps and canary rollouts

Nobody runs `kubectl apply` to ship a release. A release is a Git commit, and the cluster updates itself to match it:

- **Argo CD watches the Git repo.** When a commit lands, it brings the cluster in line, and it undoes any change made by hand.
- **Argo Rollouts releases it to a few users first.** The new version gets 20% of the traffic, then 50%, then 100%.
- **Before each step, Prometheus checks it.** If more than 2% of requests fail, or the slowest 5% take over half a second, the rollout stops and all traffic goes back to the old version. No person has to notice.

CI tests this for real on every run. It builds a throwaway Kubernetes cluster, runs a Git server inside it, and installs Argo CD, Argo Rollouts and Prometheus. Then it pushes three releases:

<p align="center"><img src="docs/media/gitops-canary.png" alt="Chart of live traffic by release during the CI run: a broken v2 gets a slice of traffic, fails its check and disappears; a healthy v3 grows from 20% to 50% to 100%" width="100%"></p>

1. **v1 deploys from Git.** Argo CD picked up the commit within seconds.
2. **v2 is broken on purpose: 30% of its requests fail.** It got 20% of the traffic. Prometheus measured a 34% error rate, and the rollout was aborted about 40 seconds after the commit. Only v1 kept serving, and the failed check was recorded. The fix was then a `git revert`, like any other change.
3. **v3 is healthy.** It passed both checks and was promoted to 100% with no one touching the cluster.

Where it lives:
- `deploy/k8s/overlays/progressive/`: the Rollout, the checks (an AnalysisTemplate) and Prometheus.
- `deploy/gitops/`: the Argo CD Application and the in-cluster Git server.
- `scripts/e2e-gitops.sh`: the test that proves all of the above.

The chart is drawn from that run's own records by `scripts/render_gitops_timeline.py`.

**Honest scope:**
- The Git server runs inside the test cluster, so the test needs no outside service. A real setup would point Argo CD at GitHub.
- The checks use traffic from a load generator, not real users.

## For technical reviewers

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

### Why it is built this way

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

### Built for a real job posting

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

### Run it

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

**The dashboard with sample traffic**: after `scripts/e2e-kind.sh`, run
`kubectl -n outage-local port-forward svc/outage-api 8080:80`, open http://localhost:8080 and run
`python scripts/demo_traffic.py http://localhost:8080`.

### Deploy to a cloud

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

### What has and has not been verified

The application, the SQS path, the AWS Terraform and the Kubernetes deployment are exercised by tests.
**Nothing here has been deployed to a live AWS or Azure account**, and the Service Bus adapter has not run
against a real namespace. [docs/VERIFICATION.md](docs/VERIFICATION.md) lists exactly what was checked and how.

### API

| Method | Path | |
|---|---|---|
| `POST` | `/reports` | Submit a report. Header `Idempotency-Key` (8-100 chars) required. 201 created, 200 replay, 409 key reused with a different body, 422 invalid |
| `GET` | `/reports/{id}` | Report with status `pending_publish`, `queued` or `grouped` and its incident |
| `GET` | `/incidents?status=open` | Incidents, newest activity first |
| `GET` | `/reports?limit=20` | Most recent reports |
| `GET` | `/stats` | Counts shown on the dashboard |
| `GET` | `/` | Gridwatch dispatcher dashboard (static page that polls the endpoints above every 1.5 s) |
| `GET` | `/healthz`, `/readyz`, `/metrics` | Liveness, readiness (database check), Prometheus metrics |

```json
POST /reports
Idempotency-Key: 5f0c1f9e-app-retry-1
{"account_id": "ACCT-1001", "postal_code": "T2P 1J9",
 "description": "Power out on the whole block", "reported_at": "2026-12-08T17:42:00-07:00"}
```

Only Alberta postal codes (`T`) are accepted; `reported_at` must carry a timezone and be within the last two days.

### Layout

```
src/outage/          api, relay, worker, queue adapters (SQS, Service Bus), SQL schema, dashboard page
tests/               34 tests against real PostgreSQL; SQS tests via moto
infra/aws/           Terraform: SQS + DLQ, IRSA roles, ECR, Secrets Manager, KMS, CloudWatch alarms, SNS
infra/azure/         Terraform: Service Bus, managed identities + federation, ACR, Key Vault, Azure Monitor
deploy/k8s/          Kustomize base + local (kind), aws (EKS) and azure (AKS) overlays
monitoring/          Prometheus alert rules, Grafana dashboard
scripts/             kind e2e test, smoke test, demo traffic, overlay rendering, secret sync
docs/                architecture, runbook, verification record, screenshots and recording
```

## License

MIT
