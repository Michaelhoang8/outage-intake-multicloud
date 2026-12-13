#!/usr/bin/env bash
# GitOps + progressive delivery, end to end, on a local Kubernetes cluster (kind). Used by CI.
#
#   1. Install Argo CD and Argo Rollouts, and a Git server inside the cluster.
#   2. Push the manifests to that Git server. Argo CD deploys release v1 from Git.
#   3. Commit release v2, which fails 30% of requests on purpose. The canary gets ~20% of traffic,
#      Prometheus shows the errors, and Argo Rollouts aborts it on its own. Users stay on v1.
#   4. Revert the commit (the GitOps way to say "we're not shipping that").
#   5. Commit release v3 (healthy). It is promoted 20% -> 50% -> 100% after passing each check.
#
# Every 5 seconds a sampler records traffic and errors per release from Prometheus, and each step
# is logged, into $OUT (timeline.jsonl, events.jsonl, analysisruns.json). CI keeps them as an artifact.
set -euo pipefail

CLUSTER="${CLUSTER:-outage-e2e}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${OUT:-$ROOT/.e2e-artifacts}"
NS=outage-local
ARGOCD_VERSION=v3.6.6
ROLLOUTS_VERSION=v1.10.2
SAMPLER_PID=""
mkdir -p "$OUT"
: > "$OUT/events.jsonl"
: > "$OUT/timeline.jsonl"
START=$(date +%s)

log() {  # log EVENT "detail" -> stdout and events.jsonl
  local t=$(( $(date +%s) - START ))
  echo "[$(printf '%4d' "$t")s] $1: $2"
  printf '{"t":%d,"event":"%s","detail":"%s"}\n' "$t" "$1" "$2" >> "$OUT/events.jsonl"
}

cleanup() {
  status=$?
  [[ -n "$SAMPLER_PID" ]] && kill "$SAMPLER_PID" 2>/dev/null || true
  kubectl -n "$NS" get analysisruns -o json > "$OUT/analysisruns.json" 2>/dev/null || true
  kubectl -n "$NS" get rollout outage-api -o yaml > "$OUT/rollout.yaml" 2>/dev/null || true
  if [[ $status -ne 0 ]]; then
    echo "::group::Diagnostics (test failed)"
    kubectl -n argocd get application outage-intake -o yaml | sed -n '/^status:/,$p' | head -80 || true
    kubectl -n "$NS" get rollout,rs,pods,analysisruns -o wide || true
    kubectl -n "$NS" describe rollout outage-api | tail -40 || true
    kubectl -n "$NS" get events --sort-by=.lastTimestamp | tail -40 || true
    kubectl -n argo-rollouts logs deploy/argo-rollouts --tail=60 || true
    kubectl -n gitops logs deploy/gitserver --tail=30 || true
    echo "::endgroup::"
  fi
  exit $status
}
trap cleanup EXIT

wait_for() {  # wait_for SECONDS "description" command...
  local timeout=$1 what=$2; shift 2
  for _ in $(seq 1 "$timeout"); do
    if "$@" >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  echo "timed out after ${timeout}s waiting for: $what" >&2
  return 1
}

git_in_pod() { kubectl -n gitops exec -i deploy/gitserver -- sh -c "$1"; }
rollout_field() { kubectl -n "$NS" get rollout outage-api -o "jsonpath=$1"; }
app_field() { kubectl -n argocd get application outage-intake -o "jsonpath=$1"; }
refresh() { kubectl -n argocd annotate application outage-intake argocd.argoproj.io/refresh=normal --overwrite >/dev/null; }

is_synced_to() { [[ "$(app_field '{.status.sync.revision}')" == "$1" && "$(app_field '{.status.sync.status}')" == "Synced" ]]; }
rollout_phase_is() { [[ "$(rollout_field '{.status.phase}')" == "$1" ]]; }
rollout_aborted() { [[ "$(rollout_field '{.status.abort}')" == "true" ]]; }
rollout_healthy_on_latest() {
  [[ "$(rollout_field '{.status.phase}')" == "Healthy" &&
     "$(rollout_field '{.status.stableRS}')" == "$(rollout_field '{.status.currentPodHash}')" ]]
}

served_releases() {  # what 60 real requests through the Service are answered by, e.g. "60 v1"
  kubectl -n "$NS" exec deploy/outage-loadgen -- sh -c \
    'for i in $(seq 60); do curl -s --max-time 2 http://outage-api/version; echo; done' \
    | sed -n 's/.*"release":"\([^"]*\)".*/\1/p' | sort | uniq -c | awk '{printf "%s %s; ", $1, $2}'
}

release() {  # release NAME FAULT_RATE "commit message" -> prints the new commit id
  git_in_pod "cd /work && printf 'RELEASE=%s\nFAULT_RATE=%s\n' '$1' '$2' > deploy/k8s/overlays/progressive/release.env \
    && git commit -q -am '$3' && git push -q /srv/outage.git main && git rev-parse HEAD"
}

promql() {  # run a PromQL query from inside the cluster, print the JSON result
  kubectl -n "$NS" exec deploy/outage-loadgen -- curl -s --max-time 4 \
    --data-urlencode "query=$1" http://outage-prometheus:9090/api/v1/query
}

sampler() {  # every 5s: requests/s and errors/s per release, plus the rollout's state
  local filter='route!~"/metrics|/healthz|/readyz|/version"'
  local by_release="* on(pod) group_left(release) outage_build_info"
  while true; do
    local t=$(( $(date +%s) - START ))
    local rps err phase step weight
    rps=$(promql "sum by (release) (rate(outage_http_request_seconds_count{$filter}[20s]) $by_release)" 2>/dev/null || echo '{}')
    err=$(promql "sum by (release) (rate(outage_http_request_seconds_count{$filter,status=~\"5..\"}[20s]) $by_release)" 2>/dev/null || echo '{}')
    phase=$(rollout_field '{.status.phase}' 2>/dev/null || true)
    step=$(rollout_field '{.status.currentStepIndex}' 2>/dev/null || true)
    weight=$(rollout_field '{.status.canary.weights.canary.weight}' 2>/dev/null || true)
    [[ -n "$rps" ]] || rps='{}'
    [[ -n "$err" ]] || err='{}'
    printf '{"t":%d,"phase":"%s","step":"%s","canary_weight":"%s","rps":%s,"errors":%s}\n' \
      "$t" "$phase" "$step" "$weight" "$rps" "$err" >> "$OUT/timeline.jsonl"
    sleep 5
  done
}

# --- 1. platform ----------------------------------------------------------------------------------
log setup "building images and loading them into kind"
docker build -q -t outage-intake:e2e "$ROOT" >/dev/null
docker build -q -t outage-moto:e2e -f "$ROOT/deploy/k8s/overlays/local/moto.Dockerfile" "$ROOT/deploy/k8s/overlays/local" >/dev/null
docker build -q -t outage-gitserver:e2e "$ROOT/deploy/gitops/gitserver" >/dev/null
if ! kind get clusters | grep -qx "$CLUSTER"; then
  kind create cluster --name "$CLUSTER" --wait 120s
fi
kind load docker-image --name "$CLUSTER" outage-intake:e2e outage-moto:e2e outage-gitserver:e2e

log setup "installing Argo CD $ARGOCD_VERSION and Argo Rollouts $ROLLOUTS_VERSION"
kubectl create namespace argocd --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl apply -n argocd --server-side --force-conflicts \
  -f "https://raw.githubusercontent.com/argoproj/argo-cd/$ARGOCD_VERSION/manifests/install.yaml" >/dev/null
kubectl create namespace argo-rollouts --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl apply -n argo-rollouts --server-side --force-conflicts \
  -f "https://github.com/argoproj/argo-rollouts/releases/download/$ROLLOUTS_VERSION/install.yaml" >/dev/null
kubectl apply -f "$ROOT/deploy/gitops/gitserver.yaml" >/dev/null
for d in argocd-repo-server argocd-server argocd-redis; do
  kubectl -n argocd rollout status "deploy/$d" --timeout=300s
done
kubectl -n argocd rollout status statefulset/argocd-application-controller --timeout=300s
kubectl -n argo-rollouts rollout status deploy/argo-rollouts --timeout=300s
kubectl -n gitops rollout status deploy/gitserver --timeout=120s

# --- 2. release v1 from Git -----------------------------------------------------------------------
log git "pushing the manifests to the in-cluster Git server"
tar -C "$ROOT" -cf - deploy/k8s | kubectl -n gitops exec -i deploy/gitserver -- tar -C /work -xf -
V1=$(git_in_pod "cd /work && git init -q -b main && git config user.name 'Release bot' \
  && git config user.email release@example.com && printf 'RELEASE=v1\nFAULT_RATE=0\n' > deploy/k8s/overlays/progressive/release.env \
  && git add -A && git commit -q -m 'Release v1' && git push -q /srv/outage.git main && git rev-parse HEAD")
log commit "v1 ${V1:0:7}"

kubectl apply -f "$ROOT/deploy/gitops/application.yaml" >/dev/null
refresh
wait_for 300 "Argo CD to sync v1" is_synced_to "$V1"
log argocd "synced ${V1:0:7}"
kubectl -n "$NS" wait --for=condition=complete job/outage-migrate --timeout=300s >/dev/null
wait_for 300 "v1 rollout to be healthy" rollout_phase_is Healthy
kubectl -n "$NS" rollout status deploy/outage-loadgen --timeout=120s >/dev/null
kubectl -n "$NS" rollout status deploy/outage-prometheus --timeout=120s >/dev/null
log rollout "v1 healthy, serving: $(served_releases)"

sampler & SAMPLER_PID=$!
sleep 30  # a baseline of healthy traffic in the timeline

# --- 3. a bad release is stopped automatically ----------------------------------------------------
V2=$(release v2 0.3 'Release v2 (fails 30% of requests)')
log commit "v2 ${V2:0:7}: a broken release"
refresh
wait_for 180 "Argo CD to sync v2" is_synced_to "$V2"
log argocd "synced ${V2:0:7}, canary starts at 20%"
wait_for 300 "the v2 canary to be aborted" rollout_aborted
log rollout "v2 aborted by the canary analysis"
wait_for 120 "rollout to settle on the old release" rollout_phase_is Degraded
sleep 10
SERVED=$(served_releases)
log check "after abort, serving: $SERVED"
[[ "$SERVED" == *"v1"* && "$SERVED" != *"v2"* ]] || { echo "v2 still serving after abort: $SERVED" >&2; exit 1; }
FAILED_RUN=$(kubectl -n "$NS" get analysisruns -o jsonpath='{range .items[?(@.status.phase=="Failed")]}{.metadata.name}{"\n"}{end}' | head -1)
[[ -n "$FAILED_RUN" ]] || { echo "expected a Failed AnalysisRun" >&2; exit 1; }
log analysis "$FAILED_RUN failed: error rate $(kubectl -n "$NS" get analysisrun "$FAILED_RUN" \
  -o jsonpath='{.status.metricResults[?(@.name=="error-rate")].measurements[-1].value}')"

# --- 4. revert in Git -----------------------------------------------------------------------------
REVERT=$(git_in_pod "cd /work && git revert --no-edit HEAD >/dev/null && git push -q /srv/outage.git main && git rev-parse HEAD")
log commit "revert ${REVERT:0:7}: back to v1 in Git"
refresh
wait_for 180 "Argo CD to sync the revert" is_synced_to "$REVERT"
wait_for 180 "rollout to be healthy on v1 again" rollout_phase_is Healthy
log rollout "healthy on v1 again, serving: $(served_releases)"
sleep 20

# --- 5. a good release goes all the way -----------------------------------------------------------
V3=$(release v3 0 'Release v3')
log commit "v3 ${V3:0:7}: a healthy release"
refresh
wait_for 180 "Argo CD to sync v3" is_synced_to "$V3"
log argocd "synced ${V3:0:7}, canary starts at 20%"
wait_for 240 "v3 to reach 50%" bash -c "[[ \$(kubectl -n $NS get rollout outage-api -o jsonpath='{.status.currentStepIndex}') -ge 3 ]]"
log rollout "v3 passed its first check, now at 50%"
wait_for 300 "v3 to be fully promoted" rollout_healthy_on_latest
log rollout "v3 promoted to 100%"
sleep 15
SERVED=$(served_releases)
log check "after promotion, serving: $SERVED"
[[ "$SERVED" == *"v3"* && "$SERVED" != *"v1"* ]] || { echo "v3 not the only release serving: $SERVED" >&2; exit 1; }
SUCCESSFUL=$(kubectl -n "$NS" get analysisruns -o jsonpath='{range .items[?(@.status.phase=="Successful")]}{.metadata.name}{"\n"}{end}' | wc -l)
[[ "$SUCCESSFUL" -ge 2 ]] || { echo "expected 2 successful AnalysisRuns for v3, got $SUCCESSFUL" >&2; exit 1; }
log analysis "$SUCCESSFUL canary checks passed for v3"

sleep 20  # a tail of v3-only traffic in the timeline
log done "GITOPS E2E PASSED"
