# Gridwatch

<p align="center">
  <img src="docs/media/gridwatch.webp" alt="A panel of switches, one for each part of Calgary. Switches trip and turn orange, then red, as people report the power being out" width="100%">
</p>

When the power goes out, dozens of people report it within minutes. Gridwatch works out which reports are about the same
outage, so whoever's on shift sees "a big one downtown, 7 reports" instead of 7 separate tickets.

Each switch is one part of Calgary. It trips when someone there reports an outage, and gets redder as more come in. The
recording is the real thing running on one computer with sample reports.

It can run on Amazon's cloud (AWS) or Microsoft's (Azure). It hasn't been on a paid account with either. Here's
[what has been checked and what hasn't](docs/VERIFICATION.md).

## Keep the lights on

Most big blackouts don't start big. One line fails, its power squeezes onto the lines next to it, and those fail
too. This page puts you in charge of breaking Germany's real high-voltage grid to see when that happens.

<p align="center">
  <img src="docs/media/gridlock.webp" alt="A storm near Hamburg breaks 20 power lines and the failure spreads across Germany in waves" width="100%">
</p>

- **The same storm can be a nuisance or a disaster.** I sent 585 storms at the grid on the same winter evening. With
  lines kept at 70% or less, the worst cut off 8.6 GW. With lines run right to the limit, 33 of the storms cut off more
  than 10 GW, and the worst took out 20.4 GW, a third of the country's demand.
- **One broken line is usually fine.** It set off more failures for 19 of 852 lines with room to spare, and 60 without.
- **That spare room costs money.** It adds 35% to the day's running costs, because dearer power stations have to run.

Open [`gridlock/index.html`](gridlock/index.html) in a browser. It is one file and works offline.

<details>
<summary>How it works and where it falls short</summary>

- `gridlock/dispatch.py` picks the cheapest power stations for each hour of the day that keep every line within its
  allowance, using [PyPSA](https://github.com/PyPSA/PyPSA). The page looks at 5 p.m., the busiest hour.
- When lines fail, the page works out the new flow on all 852 lines and 96 transformers (a DC power flow). Anything over
  120% of its limit switches off, and it repeats until nothing else trips. If part of the grid is cut off, its supply
  and demand are scaled to match.
- The flows match PyPSA's own within half a megawatt. The page's JavaScript and a separate Python version agree on
  the power lost and the number of lines that trip.
- Line limits, demand and costs are estimates in the source data. Three lines are widened, as PyPSA's own example does,
  because the towns behind them could not be served otherwise.
- It leaves out voltage, timing, imports from other countries, and operators stepping in. Real grids also plan around
  the loss of any one line directly, which the 70% rule only roughly copies. Use it to understand blackouts, not to
  predict one.
- Rebuild the page with `python -m gridlock.build`.

Grid data: the [SciGRID-DE example network](https://github.com/PyPSA/PyPSA/tree/master/examples/networks/scigrid-de)
by the PyPSA contributors, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), drawn from
[OpenStreetMap](https://www.openstreetmap.org/copyright). Station output was worked out from it here. Typeface: Barlow
(SIL Open Font License).

</details>

## What happens to a report

1. **Someone reports an outage** from an app or website. It's saved safely, even if part of the system is down at that
   moment, and pressing the button twice doesn't count twice.
2. **It gets sorted.** Reports from the same area (the first three characters of a postal code, like `T2P` for downtown)
   within 30 minutes of each other become one outage.
3. **It shows up on the board** a few hundredths of a second later.
4. **If something breaks, someone's told**, with a [step-by-step guide](docs/RUNBOOK.md) for each alarm.

The cloud setup is all written as code (Terraform for both clouds, Kubernetes for the rest), so it's rebuilt the same way
every time. Every change starts a real Kubernetes cluster, puts everything on it, sends reports through and
[checks the results](https://github.com/Michaelhoang8/outage-intake-multicloud/actions). Nobody's password or access key is in the code,
and each program can only touch what it needs.

## Following one report, and making it 19 times faster

Three separate programs handle each report, and they never talk to each other directly. When something is slow, which one is to blame? Press on any report on the board to find out:

<p align="center"><img src="docs/media/journey.webp" alt="One report took 26 thousandths of a second: received, saved, sent on, then matched to an outage, with some waiting in between" width="80%"></p>

The answer was a surprise: **95% of the time, nobody was working.** The program that sends reports onward was asleep, checking for new ones once a second. Now the database wakes it the moment a report is saved. If that signal is ever missed, the old timer still catches it.

| 60 reports sent at random moments | Before | After |
| --- | ---: | ---: |
| Typical time from arriving to being on the board | 593 ms | **31 ms** |
| Slowest 1 in 20 | 997 ms | **42 ms** |

Measured on one computer with a stand-in for the cloud queue, so real clouds will add network time to both columns.

**How it works.** The trace position (W3C `traceparent`) is saved inside the outbox row and then inside the queue message, so the API, the relay and the workers all add to one [OpenTelemetry](https://opentelemetry.io) trace. It also continues a trace the caller started. Set `OTEL_EXPORTER_OTLP_ENDPOINT` to send the same traces to Jaeger, Tempo or a cloud provider. Every log line carries its trace id. If tracing breaks, reports are unaffected.

**The promise:** 99% of reports on the map within 10 seconds. Two burn-rate alerts watch it: one pages someone when the month's allowance is going fast, one opens a ticket for a slow leak. CI feeds both alerts healthy, broken, leaking and silent traffic to check they fire only when they should, and checks that a real Jaeger server receives all six steps.

[Tracing](src/outage/tracing.py) · [Alerts](monitoring/alerts.yml) · [Alert tests](monitoring/alerts.test.yml)

## Safe releases: GitOps and canary rollouts

Nobody runs `kubectl apply` to ship a release. A release is a Git commit, and the cluster updates itself to match it:

- **Argo CD watches the Git repo.** When a commit lands, it brings the cluster in line, and it undoes any change made by hand.
- **Argo Rollouts releases it to a few users first.** The new version gets 20% of the traffic, then 50%, then 100%.
- **Before each step, Prometheus checks it.** If more than 2% of requests fail, or the slowest 5% take over half a second, the rollout stops and all traffic goes back to the old version. No person has to notice.

CI tests this for real on every run. It builds a throwaway Kubernetes cluster, runs a Git server inside it, and installs Argo CD, Argo Rollouts and Prometheus. Then it pushes three releases:

<p align="center"><img src="docs/media/releases.webp" alt="Traffic by version during one run: a broken version gets a small slice, fails its check and disappears; a good one grows until it has everything" width="100%"></p>

1. **v1 deploys from Git.** Argo CD picked up the commit within seconds.
2. **v2 is broken on purpose: 30% of its requests fail.** It got 20% of the traffic. Prometheus measured a 35% error rate, and the rollout was stopped 38 seconds after the commit. Only v1 kept serving, and the failed check was recorded. The fix was then a `git revert`, like any other change.
3. **v3 is healthy.** It passed both checks and was promoted to 100% with no one touching the cluster.

Where it lives:
- `deploy/k8s/overlays/progressive/`: the Rollout, the checks (an AnalysisTemplate) and Prometheus.
- `deploy/gitops/`: the Argo CD Application and the in-cluster Git server.
- `scripts/e2e-gitops.sh`: the test that proves all of the above.

The chart is drawn from one run's own records by `scripts/render_gitops_timeline.py`.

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

### Run it

**Tests** (needs Python 3.11+ and a PostgreSQL server):

```sh
pip install -e ".[dev]"
DATABASE_URL=postgresql://postgres:postgres@localhost:5432/postgres pytest -v
```

The SQS tests start an in-process [moto](https://github.com/getmoto/moto) server, so no AWS account is needed.

**Whole system on one computer** (same requirements, then open http://127.0.0.1:8080):

```sh
export DATABASE_URL=postgresql://postgres:postgres@localhost:5432/postgres
python scripts/run_local.py
python scripts/demo_traffic.py http://127.0.0.1:8080
```

**Whole system on Kubernetes** (needs Docker, [kind](https://kind.sigs.k8s.io/) and kubectl):

```sh
scripts/e2e-kind.sh
```

This builds the images, deploys PostgreSQL, an SQS emulator, the migration job, the API, the relay and
two workers, submits reports, waits for them to be grouped, and checks that a poison message reaches the
dead-letter queue.

**The board with sample reports**: after `scripts/e2e-kind.sh`, run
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
| `GET` | `/` | The board (one page that polls the endpoints above every 1.5 s) |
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
tests/               63 tests against real PostgreSQL; SQS tests via moto
infra/aws/           Terraform: SQS + DLQ, IRSA roles, ECR, Secrets Manager, KMS, CloudWatch alarms, SNS
infra/azure/         Terraform: Service Bus, managed identities + federation, ACR, Key Vault, Azure Monitor
deploy/k8s/          Kustomize base + local (kind), aws (EKS) and azure (AKS) overlays
monitoring/          Prometheus alert rules, Grafana dashboard
scripts/             kind e2e test, smoke test, demo traffic, overlay rendering, secret sync
docs/                architecture, runbook, verification record, screenshots and recording
```

## Licences

MIT for the code. The typefaces are Permanent Marker (Apache 2.0) and Barlow (SIL Open Font License); their licences sit
beside the [font files](src/outage/fonts).
