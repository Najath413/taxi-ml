#!/usr/bin/env bash
# Stores a GitHub token in the cluster so it can pull the PRIVATE image from ghcr.io.
# Run it yourself, once per cluster. The token is typed hidden, never written to disk or Git,
# and never appears in a command line (other users' `ps` can't see it).
#
# The token: GitHub -> Settings -> Developer settings -> Personal access tokens -> Tokens (classic)
# -> Generate new token, scope ONLY "read:packages" (ghcr.io doesn't accept fine-grained tokens).
set -euo pipefail

read -r -p "GitHub username [Najath413]: " user
user=${user:-Najath413}
read -r -s -p "Token with read:packages (hidden): " token
echo
[ -n "$token" ] || { echo "No token given."; exit 1; }

# The Secret, built in memory and sent through stdin (printf is a shell builtin: no process args)
auth=$(printf '%s:%s' "$user" "$token" | base64 | tr -d '\n')
config=$(printf '{"auths":{"ghcr.io":{"auth":"%s"}}}' "$auth" | base64 | tr -d '\n')
unset token auth

kubectl create namespace taxi --dry-run=client -o yaml | kubectl apply -f - >/dev/null
printf 'apiVersion: v1\nkind: Secret\nmetadata:\n  name: ghcr-pull\n  namespace: taxi\ntype: kubernetes.io/dockerconfigjson\ndata:\n  .dockerconfigjson: %s\n' "$config" \
  | kubectl apply -f -
unset config

# Pods that failed to pull earlier retry by themselves; this just makes it immediate.
kubectl -n taxi delete pod -l app=taxi-api --ignore-not-found >/dev/null
echo "Done. Watch the API start: kubectl -n taxi get pods -w"
