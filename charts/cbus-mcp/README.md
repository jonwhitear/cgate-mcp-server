# cbus-mcp chart

A generic chart for the `cbus-mcp` server: one replica (`Recreate`), a ClusterIP Service,
liveness on `/healthz`, readiness on `/readyz`, and the bearer token read from an existing
Secret that this chart never creates.

It contains nothing specific to any one installation. Keep your own values (C-Gate host,
project, networks, image tag, namespace labels) in your deployment repository, starting from
[values.example.yaml](values.example.yaml). Copy the chart in, or install it from a checkout:

```
helm upgrade --install cbus-mcp charts/cbus-mcp -n <namespace> -f <your-values.yaml>
```

Required values: `cgate.host`, `cgate.project`, `cgate.networks`, and an existing Secret named
by `auth.secretName` with the token under `auth.secretKey`:

```
kubectl -n <namespace> create secret generic cbus-mcp --from-literal=token="$(openssl rand -hex 32)"
```

Defaults are safe: `readOnly: true`, no CPU limit, no NetworkPolicy, no Host allowlist.
`image.tag` defaults to `v<appVersion>`; pin it explicitly in your values.
