#!/usr/bin/env bash
# End-to-end test on a local Kubernetes cluster (kind). Used by CI; runs locally with Docker + kind + kubectl.
#   1. build the app image and the moto (AWS emulator) image, load them into kind
#   2. deploy deploy/k8s/overlays/local (Postgres, moto SQS + DLQ, migrate Job, api, relay, 2 workers)
#   3. submit reports through the API and wait until the worker has grouped them into incidents
#   4. send a poison message and check it lands in the dead-letter queue
set -euo pipefail

CLUSTER="${CLUSTER:-outage-e2e}"
NS=outage-local
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PF_PID=""

cleanup() {
  status=$?
  [[ -n "$PF_PID" ]] && kill "$PF_PID" 2>/dev/null || true
  if [[ $status -ne 0 ]]; then
    echo "::group::Diagnostics (test failed)"
    kubectl -n "$NS" get pods,jobs,svc -o wide || true
    kubectl -n "$NS" get events --sort-by=.lastTimestamp | tail -40 || true
    for d in outage-api outage-relay outage-worker outage-postgres outage-moto; do
      echo "--- logs: $d"; kubectl -n "$NS" logs "deploy/$d" --all-containers --tail=80 || true
    done
    for j in outage-migrate outage-queue-setup; do
      echo "--- logs: job/$j"; kubectl -n "$NS" logs "job/$j" --tail=80 || true
    done
    echo "::endgroup::"
  fi
  exit $status
}
trap cleanup EXIT

echo "--- build images"
docker build -t outage-intake:e2e "$ROOT"
docker build -t outage-moto:e2e -f "$ROOT/deploy/k8s/overlays/local/moto.Dockerfile" "$ROOT/deploy/k8s/overlays/local"

if ! kind get clusters | grep -qx "$CLUSTER"; then
  kind create cluster --name "$CLUSTER" --wait 120s
fi
kind load docker-image --name "$CLUSTER" outage-intake:e2e outage-moto:e2e

echo "--- deploy"
kubectl apply -k "$ROOT/deploy/k8s/overlays/local"
kubectl -n "$NS" rollout status deploy/outage-postgres --timeout=180s
kubectl -n "$NS" rollout status deploy/outage-moto --timeout=180s
kubectl -n "$NS" wait --for=condition=complete job/outage-queue-setup --timeout=180s
kubectl -n "$NS" wait --for=condition=complete job/outage-migrate --timeout=180s
for d in outage-api outage-relay outage-worker; do
  kubectl -n "$NS" rollout status "deploy/$d" --timeout=180s
done

echo "--- exercise the API"
kubectl -n "$NS" port-forward svc/outage-api 18080:80 >/tmp/port-forward.log 2>&1 &
PF_PID=$!
for _ in $(seq 1 30); do curl -fsS http://127.0.0.1:18080/readyz >/dev/null 2>&1 && break; sleep 1; done

python3 "$ROOT/scripts/smoke.py" http://127.0.0.1:18080

echo "--- poison message goes to the dead-letter queue"
kubectl -n "$NS" exec deploy/outage-moto -- python -c '
import boto3, json, time
sqs = boto3.client("sqs", region_name="ca-central-1", endpoint_url="http://127.0.0.1:5000",
                   aws_access_key_id="local", aws_secret_access_key="local")
q = sqs.get_queue_url(QueueName="outage-reports")["QueueUrl"]
dlq = sqs.get_queue_url(QueueName="outage-reports-dlq")["QueueUrl"]
sqs.send_message(QueueUrl=q, MessageBody=json.dumps({"not": "a report"}))
for _ in range(60):
    msgs = sqs.receive_message(QueueUrl=dlq, MaxNumberOfMessages=10,
                               MessageSystemAttributeNames=["ApproximateReceiveCount"]).get("Messages", [])
    if msgs:
        assert json.loads(msgs[0]["Body"]) == {"not": "a report"}, msgs
        print("poison message is in the DLQ after", msgs[0].get("Attributes", {}).get("ApproximateReceiveCount", "?"), "receives")
        break
    time.sleep(1)
else:
    raise SystemExit("poison message never reached the DLQ")
'
echo "E2E PASSED"
