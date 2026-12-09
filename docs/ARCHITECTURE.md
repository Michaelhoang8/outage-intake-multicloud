# Architecture

## Components

| Component | Runs as | Needs | Scales |
|---|---|---|---|
| `api` | Deployment, 2 replicas | PostgreSQL | Horizontally; stateless |
| `relay` | Deployment, 1 replica | PostgreSQL, queue **send** | More replicas are safe (`FOR UPDATE SKIP LOCKED`) |
| `worker` | Deployment, 2 replicas | PostgreSQL, queue **receive/delete** | Horizontally; grouping is serialised per area |
| `migrate` | Job | PostgreSQL | Runs once per deploy; idempotent and guarded by an advisory lock |

All four are the same image (`python -m outage api|relay|worker|migrate`), running as a non-root user
with a read-only root filesystem, no Linux capabilities and the `RuntimeDefault` seccomp profile.

## Data flow and guarantees

1. `POST /reports` validates the body, then inserts the report **and** an outbox row in one transaction.
   If the commit succeeds, the report will reach the queue; if it fails, nothing was published.
2. The relay locks a batch of unpublished outbox rows, sends each to the queue, and marks it published
   in the same transaction. A crash between sending and committing means the row is sent again:
   **at-least-once delivery**.
3. The worker receives a message and, in one transaction, locks the report row, takes a per-area
   advisory lock, joins or opens an incident, and links the report to it. Only after the commit does it
   acknowledge the message. If the report already has an incident, the message is a duplicate and is
   acknowledged without changes: **effectively-once grouping**.
4. Failures are released back to the queue. After 5 deliveries (SQS `maxReceiveCount`, Service Bus
   `max_delivery_count`) the message is dead-lettered and an alarm fires.

### Incident grouping rule

A report joins the open incident in the same forward sortation area whose activity window
(`opened_at` to `last_report_at`) is within 30 minutes of the report's `reported_at`. Reports may arrive
out of order, so the window can extend backwards as well as forwards. Otherwise a new incident opens.

## Identity and access

| Workload | AWS (IRSA role) | Azure (user-assigned identity, federated) |
|---|---|---|
| api | none | none |
| relay | `sqs:SendMessage`, `GetQueueAttributes`, `GetQueueUrl` on the reports queue | `Azure Service Bus Data Sender` on the queue |
| worker | `sqs:ReceiveMessage`, `DeleteMessage`, `ChangeMessageVisibility`, `GetQueueAttributes`, `GetQueueUrl` on the reports queue | `Azure Service Bus Data Receiver` on the queue |

Each role trusts exactly one Kubernetes service account (`system:serviceaccount:outage:<name>`).
Service Bus local (SAS key) authentication is disabled, so there are no connection strings to leak.
The SQS queue policies deny any request that is not made over TLS.

## Choices left out on purpose

- **The database and the clusters are inputs, not outputs.** EKS/AKS and RDS/Azure Database for PostgreSQL
  are usually owned by a platform team; provisioning them here would mostly duplicate well-known modules.
- **No exactly-once queue features** (SQS FIFO, Service Bus duplicate detection). The worker is idempotent,
  which is simpler and works identically on both clouds.
- **Terraform state** uses the local backend in this repository. A real deployment would add an S3 or
  Azure Storage backend with locking; it is a few lines and depends on the account layout.
