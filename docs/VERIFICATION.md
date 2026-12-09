# Verification record

What was actually checked, how, and what was not. CI re-runs the automated parts on every push
(see the badge in the README for the current status).

## Checked

| Area | How | Result |
|---|---|---|
| Application logic | `pytest`: 34 tests against a real PostgreSQL server (PostgreSQL 19 locally, 16 in CI) | All pass |
| Idempotency and validation | API tests: replay returns the original id, key reuse with a different body is 409, non-Alberta / malformed postal codes, naive or implausible timestamps, bad account ids are 422 | Pass |
| Concurrency | 4 threads grouping 12 reports for the same area at once: exactly one incident with 12 reports | Pass |
| SQS path | Same pipeline through the real `boto3` SQS client against a moto server, including a poison message moving to the DLQ after `maxReceiveCount` | Pass |
| Real entry points | `python -m outage migrate` (twice, idempotent), `api`, `relay` and two `worker` processes running separately against PostgreSQL and the Terraform-created SQS queue on moto. 5 reports became 2 incidents (T2P x4, T3A x1); a replayed submission returned `created: false`; SIGTERM stopped every process cleanly | Pass |
| Smoke and DLQ scripts | `scripts/smoke.py` run three times in a row against the running processes (rerun-safe); the DLQ check from `scripts/e2e-kind.sh` run against the same queue | Pass |
| Packaging | Wheel built, installed into a clean virtualenv, `migrate` run from it (confirms `schema.sql` ships in the package) | Pass |
| AWS Terraform | `fmt`, `validate`, `tflint` (recommended preset); `apply` of all 19 resources against moto, attributes inspected (IAM actions, IRSA subjects, KMS-encrypted SNS topic, both alarms), then `destroy` | Pass |
| Azure Terraform | `fmt`, `validate` with azurerm 5.16, `tflint` (recommended preset) | Pass |
| Kubernetes manifests | All three overlays rendered with Kustomize and validated against Kubernetes 1.31 schemas in strict mode (21 local, 12 AWS, 12 Azure resources) | Pass |
| Overlay rendering and secret sync scripts | Run with stub `terraform`/`aws`/`az`/`kubectl`: placeholders all filled; a password containing `@ / : #` is URL-encoded and round-trips through SQLAlchemy's URL parser | Pass |
| Security scan | `trivy config` over Terraform, Kubernetes manifests and Dockerfiles at HIGH/CRITICAL | 0 findings (after adding a customer-managed KMS key for SNS, a deny-by-default Key Vault network ACL, and hardening the local test containers) |
| Dashboard | The page and its `/reports` and `/stats` endpoints are tested (user text is only ever set with `textContent`); the README recording (animated WebP and MP4) and screenshot were captured with headless Chrome from the full stack (API, relay, 2 workers, PostgreSQL, SQS on moto) running locally, fed by `scripts/demo_traffic.py` | Pass |
| Alert rules | Loaded by a Prometheus server, which rejects invalid PromQL at load time | Loaded |
| Shell and workflow | `shellcheck` on every script, `actionlint` on the workflow | Clean |

## Checked in CI (GitHub Actions)

The development environment had no access to Docker Hub, so these first ran on GitHub Actions:

| Check | Result on the first green run |
|---|---|
| `docker build` of the app image and the moto test image | Built |
| `scripts/e2e-kind.sh` on a kind cluster: Postgres, moto SQS + DLQ, migrate Job, api, relay, 2 workers | Smoke test passed in-cluster; a poison message reached the DLQ after 6 receives (`maxReceiveCount` 5) |
| AWS Terraform `apply` / `destroy` against moto with the latest AWS provider | 18 resources (no alarm e-mail subscription in CI) created and destroyed |
| `kubeconform -strict` against Kubernetes 1.31 | 45 resources valid across the three overlays |
| `promtool check rules` | 5 rules found, valid |
| `trivy config` (HIGH/CRITICAL, blocking) | Pass |
| `trivy image` (HIGH/CRITICAL, fixed issues only, report only) | 0 after adding Debian security updates to the image (was 7 HIGH in OpenSSL/zstd) |

Two CI fixes were needed on the way: moto 5.1 cannot decode the current AWS provider's CBOR CloudWatch
requests (pinned to 5.2, which was also used locally), and the e2e dead-letter check read a message
attribute it had not requested.

## Known emulator differences (moto)

- moto does not store an SQS queue's `RedriveAllowPolicy`, so that one resource is skipped when
  `emulator_endpoint` is set; it is always created on real AWS.
- After `apply`, a second `plan` against moto shows an in-place update caused only by moto reformatting
  the redrive-policy JSON (Terraform labels it "whitespace changes"). Real AWS returns compact JSON.

## Not verified

- **No deployment to a live AWS or Azure account.** IAM trust policies, workload identity federation and
  Azure role assignments are written to the providers' documented formats but have not been exercised by
  real EKS/AKS clusters.
- **The Azure Service Bus adapter has not run against a real namespace** (Microsoft does not offer an
  in-process emulator for it). Its configuration validation is unit-tested.
- The Grafana dashboard JSON has not been imported into a running Grafana.
