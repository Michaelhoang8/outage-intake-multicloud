#!/usr/bin/env bash
# Build the Kubernetes Secret `outage-secrets` (DATABASE_URL) from AWS Secrets Manager.
# usage: DB_HOST=mydb.xxxx.ca-central-1.rds.amazonaws.com scripts/sync-secret-aws.sh
# The password is piped straight into kubectl and never printed or written to disk.
set -euo pipefail
: "${DB_HOST:?set DB_HOST to the PostgreSQL host}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NS="${NS:-outage}"
secret_arn="$(terraform -chdir="$ROOT/infra/aws" output -raw db_secret_arn)"
json="$(aws secretsmanager get-secret-value --secret-id "$secret_arn" --query SecretString --output text)"
url="$(python3 -c 'import json,sys,urllib.parse as u
d = json.loads(sys.stdin.read())
user, pw, name = u.quote(d["username"], safe=""), u.quote(d["password"], safe=""), d["dbname"]
print("postgresql://%s:%s@%s:5432/%s?sslmode=require" % (user, pw, sys.argv[1], name))' "$DB_HOST" <<<"$json")"
kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" create secret generic outage-secrets --from-literal=DATABASE_URL="$url" \
  --dry-run=client -o yaml | kubectl apply -f -
echo "secret outage-secrets updated in namespace $NS"
