# Kubernetes Lab 02: Kustomize Overlay Backend Drift

Catch an overlay that silently sends a Service to the wrong Deployments. The
base and production select only the stable workload. Staging intentionally
selects stable and preview. A broken production overlay makes that same selector
change, so preview unexpectedly starts matching the production Service.

[Lab 01](https://github.com/invisiblemonsters/kube-lab-01-service-wiring-check)
checks whether each selected workload has the named `targetPort`. Both example
Deployments here declare `http`, so that check alone can't catch this mistake.
Lab 02 checks **which workloads are selected**, after Kustomize applies patches,
name prefixes, and namespaces.

## Run it

Requires Python 3.10+, PyYAML, and `kubectl` with Kustomize v5 on `PATH`.
From the repository root:

```sh
python -m pip install -r requirements.txt
python check_overlay.py examples/contract.json
python check_overlay.py examples/drift.json
```

The first check passes on all three environments. The second exits 1 and prints:

```text
DRIFT production: Service production/prod-storefront: missing []; unexpected [prod-storefront-preview]
```

## Use it in CI

Keep a JSON contract next to the Kustomize directories. Each environment names a
render directory (relative to the contract), a Service by its **rendered** name
and namespace, and the exact nonempty list of rendered Deployment names allowed
behind it. Review contract changes separately from selector changes. Only
Deployment pod template labels in the Service's namespace are compared, and all
selector keys must match. Omitted namespaces mean `default`.

Exit codes: `0` all environments match, `1` drift (including a missing or
selectorless Service), `2` invalid input or render error. A render error takes
precedence if a different environment also has drift.

## Tests

```sh
python -m unittest discover -v
```

The suite runs both synthetic matcher tests and real `kubectl kustomize` renders
of local fixtures. Nothing is deployed or fetched from a Kubernetes cluster.

## Limitations

Use trusted local Kustomize trees: `kubectl kustomize` can fetch remote bases if
you configure them; these fixtures have none. This checks only `v1` Services and
`apps/v1` Deployment templates present in the render. It does not check other
workload kinds, port resolution, live pods, EndpointSlices, readiness, or
admission mutations. A match does not establish runtime traffic or health.

MIT licensed.
