"""Guardrails of free/manual Render sandbox without API calls or credentials."""
from __future__ import annotations

from pathlib import Path
import unittest
from scripts.check_demo_release import (
    REPO, CONFIG_LINES, _request, check_demo_release, validate_blueprint_text,
)


class SandboxDeploymentSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blueprint=(REPO/"render-demo-sandbox.yaml").read_text(encoding="utf-8")

    def test_reviewed_free_manual_blueprint_is_valid(self):
        self.assertIsNone(validate_blueprint_text(self.blueprint))

    def test_exactly_one_free_service(self):
        self.assertEqual(self.blueprint.count("  - type: web"),1)
        self.assertIn("    plan: free",self.blueprint)
        self.assertNotIn("    plan: starter",self.blueprint)

    def test_no_auto_deploy_or_previews(self):
        self.assertIn("    autoDeployTrigger: off",self.blueprint)
        self.assertIn("  generation: off",self.blueprint)

    def test_no_secret_database_or_disk(self):
        for risky in ("envVars:","databases:","disk:","fromDatabase:",
                      "sync: false","DATABASE_URL","META_TOKEN","GOOGLE_TOKEN",
                      "preDeployCommand:"):
            with self.subTest(value=risky):
                self.assertNotIn(risky,self.blueprint)

    def test_deploy_has_strict_health_and_only_wsgi(self):
        self.assertIn("    healthCheckPath: /healthz",self.blueprint)
        self.assertIn("hosted_demo:application",self.blueprint)
        self.assertNotIn("authenticated_server:application",self.blueprint)

    def test_paid_plan_is_rejected(self):
        altered=self.blueprint.replace("plan: free","plan: starter")
        with self.assertRaises(ValueError):
            validate_blueprint_text(altered)

    def test_automatic_deploy_is_rejected(self):
        altered=self.blueprint.replace("autoDeployTrigger: off",
                                       "autoDeployTrigger: commit")
        with self.assertRaises(ValueError):
            validate_blueprint_text(altered)

    def test_extra_service_is_rejected(self):
        altered=self.blueprint+"\n  - type: worker\n    name: secret-worker\n"
        with self.assertRaises(ValueError):
            validate_blueprint_text(altered)

    def test_secret_env_var_is_rejected(self):
        altered=self.blueprint+"    envVars:\n      - key: API_TOKEN\n"
        with self.assertRaises(ValueError):
            validate_blueprint_text(altered)

    def test_non_readonly_app_is_rejected(self):
        altered=self.blueprint.replace("hosted_demo:application","server:application")
        with self.assertRaises(ValueError):
            validate_blueprint_text(altered)

    def test_wrong_branch_is_rejected(self):
        altered=self.blueprint.replace(
            "branch: feature/nexus-guided-demo-render-blueprint-20261021",
            "branch: main")
        with self.assertRaises(ValueError):
            validate_blueprint_text(altered)

    def test_all_local_release_gates_pass(self):
        result=check_demo_release()
        self.assertTrue(result["passed"])
        self.assertTrue(result["free_plan_only"])
        self.assertTrue(result["manual_deploy_only"])
        self.assertFalse(result["real_patient_data_used"])
        self.assertFalse(result["render_service_created"])

    def test_release_gate_covers_all_http_endpoints(self):
        self.assertGreaterEqual(check_demo_release()["http_routes_tested"], 20)

    def test_url_query_cannot_store_personal_data(self):
        for path in ("/simulacao","/simulacao/dia","/simulacao/clinica"):
            self.assertEqual(_request(path,query="cpf=123")["status"],
                             "400 Bad Request")

    def test_any_write_method_is_rejected_in_demo(self):
        for path in ("/","/simulacao","/api/overview"):
            self.assertEqual(_request(path,method="POST")["status"],
                             "405 Method Not Allowed")

    def test_actual_service_is_not_claimed_created(self):
        self.assertFalse(check_demo_release()["render_service_created"])

    def test_build_contains_only_approved_dependency_file(self):
        self.assertIn("requirements-hosted-demo.txt",self.blueprint)
        self.assertIn("check_demo_release.py",self.blueprint)

    def test_non_comment_blueprint_matches_pinned_reviewed_lines(self):
        live=tuple(line.rstrip() for line in self.blueprint.splitlines()
                   if line.strip() and not line.lstrip().startswith("#"))
        self.assertEqual(live,CONFIG_LINES)


if __name__ == "__main__":
    unittest.main()
