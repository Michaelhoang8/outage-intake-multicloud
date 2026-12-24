# Runbook

Every alert links to a section here. Commands assume the namespace `outage`; on AWS use the
`aws` CLI, on Azure the `az` CLI. Replace `<env>` with the environment name (default `dev`).

## First look, for any alert

```sh
kubectl -n outage get pods -o wide
kubectl -n outage logs deploy/outage-worker --since=15m | tail -100
kubectl -n outage logs deploy/outage-relay  --since=15m | tail -100
curl -s http://<api>/readyz      # {"checks": {"database": "ok"}} when healthy
```

Logs are JSON, one object per line, with `level`, `logger`, `msg` and `trace_id`.

<a id="dead-letter"></a>
## Messages in the dead-letter queue

**Alerts:** CloudWatch `outage-<env>-reports-dlq-not-empty`, Azure Monitor `alert-outage-<env>-dead-letters`,
Prometheus `OutageWorkerErrors`.

**Meaning:** a message failed 5 deliveries. The worker never acknowledges a message it cannot process,
so the queue moved it aside. Customers' reports are still safe in PostgreSQL; only grouping is affected.

1. Find the reason in the worker logs: `invalid message` (malformed body), `report ... not found`
   (the worker points at a different database than the API), or `grouping failed` (database errors).
2. Inspect the messages without removing them:
   - AWS: `aws sqs receive-message --queue-url <dlq-url> --max-number-of-messages 10 --visibility-timeout 0`
   - Azure: Service Bus Explorer in the portal, queue `outage-reports`, sub-queue *Dead-letter*.
3. Fix the cause (configuration, a database outage, a bug), then replay:
   - AWS: `aws sqs start-message-move-task --source-arn <dlq-arn>` moves them back to the main queue.
   - Azure: resubmit from Service Bus Explorer.
4. Replay is safe: the worker is idempotent, so reports that were grouped in the meantime are skipped.
5. Malformed messages that can never succeed: record them in the incident ticket, then delete them.

<a id="backlog"></a>
## Queue backlog

**Alerts:** CloudWatch `outage-<env>-reports-oldest-message-age` (oldest message > 5 min),
Azure Monitor `alert-outage-<env>-backlog` (> 100 active messages).

**Meaning:** workers are down, crash-looping or too slow.

1. `kubectl -n outage get deploy outage-worker` and check that the pods are Running and not restarting.
2. Worker logs with `receive failed` mean the worker can't reach the queue. Check the identity:
   - AWS: the `outage-worker` service account annotation matches `terraform output worker_role_arn`.
   - Azure: the pod has the label `azure.workload.identity/use: "true"` and the service account's client ID
     matches `terraform output worker_client_id`.
3. If the workers are healthy but slow, scale out: `kubectl -n outage scale deploy/outage-worker --replicas=4`.
   Grouping is safe with any number of workers.

<a id="outbox"></a>
## Reports not reaching the queue (outbox backlog)

**Alerts:** Prometheus `OutageOutboxBacklogGrowing`, `OutageRelayPublishFailures`.

**Meaning:** reports are saved but not published, so they are not being grouped into incidents.
`GET /reports/{id}` shows `"status": "pending_publish"`.

1. Relay logs: `publish failed` shows the queue error (permissions, throttling, network).
2. The failing row is retried with backoff and keeps its error:
   `SELECT id, attempts, last_error FROM outbox WHERE published_at IS NULL ORDER BY id LIMIT 20;`
3. Check the relay identity, as in step 2 of [Queue backlog](#backlog), using `relay` in place of `worker`.
4. Nothing needs replaying once the cause is fixed: the relay picks the rows up again on its own.

<a id="api-errors"></a>
## API errors or slow responses

**Alerts:** Prometheus `OutageApiHighErrorRate` (> 5% 5xx), `OutageApiSlow` (p95 > 500 ms).

1. `curl /readyz`: if `database` is not `ok`, the problem is PostgreSQL reachability or credentials.
   Re-run `scripts/sync-secret-*.sh` if the password was rotated, then
   `kubectl -n outage rollout restart deploy/outage-api`.
2. Check API pod restarts and memory: `kubectl -n outage top pods` (needs metrics-server).
3. 4xx rates (dashboard panel *API errors*) usually point to a misbehaving client, not the service.
   A burst of 409s means a client is reusing idempotency keys for different reports.

<a id="slow-reports"></a>
## Reports are reaching the map slowly

**Alerts:** Prometheus `OutageReportsSlowFastBurn` (page), `OutageReportsSlowSlowBurn` (ticket).

**Meaning:** more reports than promised took over 10 seconds to be matched to an outage. None are lost.

1. Open the dashboard and click a few recent slow reports. The longest bar names the culprit:
   - *Waiting to be sent*: the relay is down, restarting or backing off. See [outbox](#outbox).
   - *Waiting in the queue*: not enough healthy workers. See [backlog](#backlog).
   - *Match to an outage*, slow or failed: the database is slow or locked. Check long-running queries.
2. Copy the trace id into the log search to see every line about that report, from every program.
3. `outbox notifications unavailable` in the relay log means it fell back to checking on a timer. That adds
   up to a second per report, which is not enough to cause this alert on its own.
