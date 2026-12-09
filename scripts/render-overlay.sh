#!/usr/bin/env bash
# Fill the REPLACE_* placeholders in deploy/k8s/overlays/<cloud> from `terraform output`.
# usage: scripts/render-overlay.sh aws|azure IMAGE_TAG
# Writes deploy/k8s/overlays/.rendered-<cloud>/ (git-ignored), then:
#   kubectl apply -k deploy/k8s/overlays/.rendered-<cloud>
set -euo pipefail
cloud="${1:?usage: render-overlay.sh aws|azure IMAGE_TAG}"
tag="${2:?usage: render-overlay.sh aws|azure IMAGE_TAG}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
out="$ROOT/deploy/k8s/overlays/.rendered-$cloud"
tf() { terraform -chdir="$ROOT/infra/$cloud" output -raw "$1"; }

case "$cloud" in
  aws)
    subs=(
      "REPLACE_ECR_REPOSITORY_URL=$(tf ecr_repository_url)"
      "REPLACE_SQS_QUEUE_URL=$(tf sqs_queue_url)"
      "REPLACE_RELAY_ROLE_ARN=$(tf relay_role_arn)"
      "REPLACE_WORKER_ROLE_ARN=$(tf worker_role_arn)"
    ) ;;
  azure)
    subs=(
      "REPLACE_ACR_LOGIN_SERVER=$(tf acr_login_server)"
      "REPLACE_SERVICEBUS_FQDN=$(tf servicebus_fqdn)"
      "REPLACE_RELAY_CLIENT_ID=$(tf relay_client_id)"
      "REPLACE_WORKER_CLIENT_ID=$(tf worker_client_id)"
    ) ;;
  *) echo "cloud must be aws or azure" >&2; exit 2 ;;
esac
subs+=("REPLACE_IMAGE_TAG=$tag")

mkdir -p "$out"
cp "$ROOT/deploy/k8s/overlays/$cloud/kustomization.yaml" "$out/kustomization.yaml"
for s in "${subs[@]}"; do
  key="${s%%=*}"; val="${s#*=}"
  # '|' cannot appear in ARNs, URLs or GUIDs, so it is a safe sed delimiter here.
  sed -i "s|$key|$val|g" "$out/kustomization.yaml"
done
if grep -q REPLACE_ "$out/kustomization.yaml"; then
  echo "unfilled placeholders remain in $out/kustomization.yaml" >&2; exit 1
fi
echo "rendered $out"
