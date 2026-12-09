#!/usr/bin/env bash
# Build the Kubernetes Secret `outage-secrets` (DATABASE_URL) from Azure Key Vault.
# usage: DB_HOST=mydb.postgres.database.azure.com scripts/sync-secret-azure.sh
# The password is piped straight into kubectl and never printed or written to disk.
set -euo pipefail
: "${DB_HOST:?set DB_HOST to the PostgreSQL host}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NS="${NS:-outage}"
vault="$(terraform -chdir="$ROOT/infra/azure" output -raw key_vault_name)"
password="$(az keyvault secret show --vault-name "$vault" --name database-password --query value -o tsv)"
url="$(python3 -c 'import sys,urllib.parse as u
pw = u.quote(sys.stdin.read().strip(), safe="")
print("postgresql://outage:%s@%s:5432/outage?sslmode=require" % (pw, sys.argv[1]))' "$DB_HOST" <<<"$password")"
kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" create secret generic outage-secrets --from-literal=DATABASE_URL="$url" \
  --dry-run=client -o yaml | kubectl apply -f -
echo "secret outage-secrets updated in namespace $NS"
