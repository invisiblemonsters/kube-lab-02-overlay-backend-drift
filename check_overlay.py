"""Check exact Deployment backend sets in rendered Kustomize environments."""

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import sys

import yaml


class InputError(ValueError):
    pass


@dataclass(frozen=True)
class Contract:
    environment: str
    directory: Path
    namespace: str
    service: str
    deployments: frozenset[str]

    @property
    def label(self):
        return f"{self.environment}: Service {self.namespace}/{self.service}"


def mapping(value, label):
    if not isinstance(value, dict):
        raise InputError(f"{label} must be an object")
    return value


def text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise InputError(f"{label} must be a nonblank string")
    return value


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError(f"duplicate contract key: {key!r}")
        result[key] = value
    return result


def load_contracts(path):
    root = path.resolve().parent
    data = mapping(json.loads(path.read_text(encoding="utf-8"),
                              object_pairs_hook=unique_object), "contract")
    if not data:
        raise InputError("contract must contain at least one environment")
    contracts = []
    for env, value in sorted(data.items()):
        text(env, "environment name")
        item = mapping(value, env)
        if set(item) != {"directory", "namespace", "service", "deployments"}:
            raise InputError(f"{env}: expected directory, namespace, service and deployments")
        path = Path(text(item["directory"], f"{env}.directory"))
        directory = (root / path).resolve()
        if path.anchor or not directory.is_relative_to(root) or not directory.is_dir():
            raise InputError(f"{env}: directory must be a local directory under the contract directory")
        names = item["deployments"]
        if not isinstance(names, list) or not names:
            raise InputError(f"{env}: deployments must be a nonempty array")
        names = [text(name, f"{env}.deployments entry") for name in names]
        if len(names) != len(set(names)):
            raise InputError(f"{env}: duplicate deployment in contract")
        contracts.append(Contract(env, directory, text(item["namespace"], f"{env}.namespace"),
                                  text(item["service"], f"{env}.service"), frozenset(names)))
    return contracts


def render(directory):
    # Ignore the user's kubeconfig. Kustomize renders files, not API objects.
    command = ["kubectl", "--kubeconfig", os.devnull, "--server=http://127.0.0.1:0",
               "kustomize", str(directory)]
    try:
        run = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=15)
    except FileNotFoundError as exc:
        raise InputError("kubectl is not on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise InputError("kubectl kustomize timed out after 15 seconds") from exc
    if run.returncode:
        raise InputError(f"kubectl kustomize exited {run.returncode}: {run.stderr.strip()}")
    return [doc for doc in yaml.safe_load_all(run.stdout) if doc is not None]


def string_map(value, label):
    result = mapping(value, label)
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in result.items()):
        raise InputError(f"{label} keys and values must be strings")
    return result


def check(contract, documents):
    """Return (compliant, detail). Only Deployment pod templates are candidates."""
    service = None
    deployments = {}
    for doc in documents:
        doc = mapping(doc, "rendered document")
        kind = (doc.get("apiVersion"), doc.get("kind"))
        if kind not in (("v1", "Service"), ("apps/v1", "Deployment")):
            continue
        meta = mapping(doc.get("metadata"), "resource metadata")
        if text(meta.get("namespace", "default"), "resource namespace") != contract.namespace:
            continue
        name = text(meta.get("name"), "resource name")
        if kind == ("v1", "Service") and name == contract.service:
            if service is not None:
                raise InputError(f"duplicate Service {name!r}")
            service = mapping(doc.get("spec"), f"Service {name} spec")
        elif kind == ("apps/v1", "Deployment"):
            if name in deployments:
                raise InputError(f"duplicate Deployment {name!r}")
            spec = mapping(doc.get("spec"), f"Deployment {name} spec")
            pod = mapping(spec.get("template"), f"Deployment {name} pod template")
            pod_meta = mapping(pod.get("metadata", {}), f"Deployment {name} pod metadata")
            deployments[name] = string_map(pod_meta.get("labels", {}), f"Deployment {name} pod labels")

    if service is None:
        return False, "not present in rendered namespace"
    if service.get("type") == "ExternalName" or service.get("selector") in (None, {}):
        return False, "no pod selector (selectorless or ExternalName)"
    selector = string_map(service["selector"], "Service selector")
    selected = {name for name, labels in deployments.items()
                if all(labels.get(key) == value for key, value in selector.items())}
    missing = contract.deployments - selected
    unexpected = selected - contract.deployments
    if missing or unexpected:
        return False, f"missing [{', '.join(sorted(missing))}]; unexpected [{', '.join(sorted(unexpected))}]"
    return True, f"selects [{', '.join(sorted(selected))}]"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contract", type=Path, help="JSON file declaring expected rendered backends")
    args = parser.parse_args(argv)
    try:
        contracts = load_contracts(args.contract)
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"ERROR contract: {exc}", file=sys.stderr)
        return 2
    status = 0
    for contract in contracts:
        try:
            ok, detail = check(contract, render(contract.directory))
        except (ValueError, OSError, yaml.YAMLError) as exc:
            print(f"ERROR {contract.label}: {exc}", file=sys.stderr)
            status = 2
            continue
        print(f"{'OK' if ok else 'DRIFT'} {contract.label}: {detail}")
        if not ok:
            status = max(status, 1)
    return status


if __name__ == "__main__":
    sys.exit(main())
