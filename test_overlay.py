"""Cluster-free matcher, contract and actual Kustomize CLI tests."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from check_overlay import Contract, InputError, check, load_contracts


ROOT = Path(__file__).resolve().parent


def service(selector):
    return {"apiVersion": "v1", "kind": "Service", "metadata": {"name": "shop"},
            "spec": {"selector": selector}}


def deploy(name, labels, namespace=None):
    meta = {"name": name, "labels": {"app": "shop"}}
    if namespace is not None:
        meta["namespace"] = namespace
    return {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": meta,
            "spec": {"template": {"metadata": {"labels": labels}}}}


class MatcherTests(unittest.TestCase):
    def setUp(self):
        self.contract = Contract("demo", ROOT, "default", "shop", frozenset({"stable"}))

    def test_reads_template_labels_in_same_namespace_only(self):
        manifests = [service({"app": "shop"}),
                     deploy("foreign", {"app": "shop"}, "other"),
                     deploy("different", {"app": "other"}),
                     deploy("stable", {"app": "shop"}, "default")]
        self.assertEqual(check(self.contract, manifests), (True, "selects [stable]"))

    def test_reports_missing_and_unexpected_names_deterministically(self):
        manifests = [service({"app": "shop", "track": "preview"}),
                     deploy("stable", {"app": "shop", "track": "stable"}),
                     deploy("preview-b", {"app": "shop", "track": "preview"}),
                     deploy("preview-a", {"app": "shop", "track": "preview"})]
        self.assertEqual(check(self.contract, manifests),
                         (False, "missing [stable]; unexpected [preview-a, preview-b]"))

    def test_empty_label_value_does_not_match_a_missing_key(self):
        manifests = [service({"flag": ""}), deploy("unlabelled", {}), deploy("stable", {"flag": ""})]
        self.assertEqual(check(self.contract, manifests), (True, "selects [stable]"))

    def test_missing_or_selectorless_service_does_not_pass(self):
        self.assertEqual(check(self.contract, []), (False, "not present in rendered namespace"))
        for selector in (None, {}):
            with self.subTest(selector=selector):
                ok, detail = check(self.contract, [service(selector)])
                self.assertFalse(ok)
                self.assertIn("no pod selector", detail)

    def test_duplicate_resource_identity_is_an_input_error(self):
        for duplicate in (service({"app": "shop"}), deploy("stable", {"app": "shop"})):
            with self.subTest(kind=duplicate["kind"]):
                with self.assertRaisesRegex(InputError, "duplicate"):
                    check(self.contract, [duplicate, duplicate])

    def test_rejects_nonstring_label_values(self):
        with self.assertRaisesRegex(InputError, "keys and values must be strings"):
            check(self.contract, [service({"app": True})])


class ContractTests(unittest.TestCase):
    def test_rejects_duplicate_environment_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "contract.json"
            p.write_text('{"demo": null, "demo": null}', encoding="utf-8")
            with self.assertRaisesRegex(InputError, "duplicate contract key"):
                load_contracts(p)

    def test_rejects_directory_escaping_contract_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "contract.json"
            p.write_text(json.dumps({"demo": {"directory": "..", "namespace": "default",
                                               "service": "shop", "deployments": ["stable"]}}),
                         encoding="utf-8")
            with self.assertRaisesRegex(InputError, "under the contract directory"):
                load_contracts(p)


class KustomizeCLITests(unittest.TestCase):
    def run_cli(self, contract):
        return subprocess.run([sys.executable, "check_overlay.py", str(contract)], cwd=ROOT,
                              capture_output=True, text=True, encoding="utf-8", timeout=60)

    def test_base_and_two_overlays_match_different_contracts(self):
        run = self.run_cli("examples/contract.json")
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        self.assertEqual(run.stdout.splitlines(), [
            "OK base: Service default/storefront: selects [storefront-stable]",
            "OK production: Service production/prod-storefront: selects [prod-storefront-stable]",
            "OK staging: Service staging/stage-storefront: selects [stage-storefront-preview, stage-storefront-stable]",
        ])

    def test_overlay_patch_routes_to_an_unexpected_preview_backend(self):
        run = self.run_cli("examples/drift.json")
        self.assertEqual(run.returncode, 1, run.stderr + run.stdout)
        self.assertEqual(run.stdout.strip(), "DRIFT production: Service production/prod-storefront: "
                         "missing []; unexpected [prod-storefront-preview]")
        self.assertEqual(run.stderr, "")

    def test_render_failure_is_an_input_error_not_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "contract.json"
            p.write_text(json.dumps({"broken": {"directory": ".", "namespace": "default",
                                                 "service": "shop", "deployments": ["stable"]}}),
                         encoding="utf-8")
            run = self.run_cli(p)  # Existing directory, no kustomization.yaml.
        self.assertEqual(run.returncode, 2)
        self.assertIn("kubectl kustomize exited", run.stderr)
        self.assertNotIn("DRIFT", run.stdout)


if __name__ == "__main__":
    unittest.main()
