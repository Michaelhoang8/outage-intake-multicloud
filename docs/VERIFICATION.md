# Verification record

What was actually checked, how, and what was not. CI re-runs the automated parts on every push
(see the badge in the README for the current status).

## Checked

| Area | How | Result |
|---|---|---|
| Application logic | `pytest`: 33 tests against a real PostgreSQL server (PostgreSQL 19 locally, 16 in CI) | All pass |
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
| Alert rules | Loaded by a Prometheus server, which rejects invalid PromQL at load time | Loaded |
| Shell and workflow | `shellcheck` on every script, `actionlint` on the workflow | Clean |

## Checked only in CI

The development environment had no access to Docker Hub, so these run on GitHub Actions only:
`docker build`, the kind end-to-end test (`scripts/e2e-kind.sh`), `kubeconform`, `promtool check rules`,
and the trivy image scan (report only, so that a newly published CVE in the base image does not block merges).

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
