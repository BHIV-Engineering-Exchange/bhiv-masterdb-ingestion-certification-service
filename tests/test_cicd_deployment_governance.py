"""Governance and VM deployment tests for the single MasterDB workflow."""

from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tarfile
import unittest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github/workflows/cicd.yml"


def read_workflow():
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def remote_script():
    steps = read_workflow()["jobs"]["deploy"]["steps"]
    step = next(item for item in steps if item.get("name") == "Create remote deployment script")
    script = step["run"].split("<<'BASH'\n", 1)[1].split("\nBASH\n", 1)[0] + "\n"
    return script


NAMESPACE = "bhiv"
IMAGE = "masterdb-ingestion-certification-service"
OLD_ID = "sha256:" + "a" * 64
NEW_ID = "sha256:" + "b" * 64
NEW_REF = f"{NAMESPACE}/{IMAGE}@sha256:" + "c" * 64
DB_URL = "postgresql://masterdb:dummy@postgres:5432/masterdb"

# These tests execute the actual shell script embedded in the workflow.
# Docker and curl are mocked; no real VM or production credentials are used.
MOCK_DOCKER = r"""import json, os, sys
from pathlib import Path

p = Path(os.environ["MOCK_STATE"])
s = json.loads(p.read_text())
a = sys.argv[1:]
with open(os.environ["MOCK_LOG"], "a") as f:
    f.write("docker " + " ".join(a) + "\n")

def save():
    p.write_text(json.dumps(s))

def out(x):
    print(x)
    sys.exit(0)

if a[0] == "inspect":
    target = a[-1]
    fmt = a[2] if len(a) > 3 else ""
    if target == "masterdb-postgres":
        if ".Mounts" in fmt:
            out(json.dumps([{"Type": "volume", "Destination": "/var/lib/postgresql/data", "Name": "masterdb_postgres_data"}]))
        out(s["pg_id"] if ".Id" in fmt else s["pg_health"])
    if target == "masterdb-api":
        if ".Config.Env" in fmt:
            out(json.dumps(["MASTERDB_DATABASE_URL=" + s["db_url"]]))
        if ".Mounts" in fmt:
            out(json.dumps([{"Type": "volume", "Destination": "/app/datasets", "Name": "masterdb_datasets"}]))
        if not s["api_exists"]:
            sys.exit(1)
        if ".Image" in fmt:
            out(s["current"])
        if "com.docker.compose.project" in fmt:
            out("masterdb")
        if "HostPort" in fmt:
            out("30308")
        if "Health.Status" in fmt:
            out("unhealthy" if s["fail_health"] and s["current"] == s["new_id"] else "healthy")
elif a[:2] == ["image", "inspect"]:
    ref = a[-1]
    if ref in s["images"]:
        out(s["images"][ref])
    sys.exit(1)
elif a[0] == "tag":
    s["images"][a[2]] = a[1]
    save()
    sys.exit(0)
elif a[0] == "pull":
    s["images"][a[1]] = s["new_id"]
    save()
    sys.exit(0)
elif a[0] == "compose":
    if "config" in a:
        if "--format" in a:
            if s["fail_config"]:
                sys.exit(1)
            config = {
                "services": {
                    "api": {
                        "image": s["new_ref"],
                        "container_name": "masterdb-api",
                        "environment": {"MASTERDB_DATABASE_URL": s["candidate_db_url"]},
                        "ports": [{"published": "30308", "target": 8000}],
                        "volumes": [{"type": "volume", "source": "masterdb_datasets", "target": "/app/datasets"}],
                    },
                    "postgres": {
                        "volumes": [{"type": "volume", "source": "masterdb_postgres_data", "target": "/var/lib/postgresql/data"}]
                    },
                },
                "volumes": {
                    "masterdb_postgres_data": {"name": "masterdb_postgres_data"},
                    "masterdb_datasets": {"name": s["candidate_volume"]},
                },
            }
            out(json.dumps(config))
        sys.exit(1 if s["fail_active_config"] else 0)
    if "up" in a and a[-1] == "api":
        assert "--no-deps" in a and "--pull" in a and "--no-build" in a
        files = [a[i + 1] for i, v in enumerate(a) if v == "-f"]
        import re
        ref = re.search(r"image:\s*?([^\s]+)", Path(files[-1]).read_text()).group(1)
        desired = s["images"][ref]
        if s["fail_start"] and desired == s["new_id"]:
            s["api_exists"] = False
            save()
            sys.exit(1)
        s["current"] = desired
        s["api_exists"] = True
        save()
        sys.exit(0)
sys.exit(1)
"""

MOCK_CURL = r"""import json, os, sys
from pathlib import Path

s = json.loads(Path(os.environ["MOCK_STATE"]).read_text())
with open(os.environ["MOCK_LOG"], "a") as f:
    f.write("curl " + " ".join(sys.argv[1:]) + "\n")
if s["fail_ready"] and s["current"] == s["new_id"] and sys.argv[-1].endswith("/ready"):
    print("503")
    sys.exit(22)
print("200")
"""


class TestUnifiedGovernance(unittest.TestCase):
    def test_one_workflow_and_triggers(self):
        self.assertFalse((WORKFLOW.parent / "deploy-production.yml").exists())
        d = read_workflow()
        events = d.get("on") or d[True]
        self.assertEqual(set(events), {"push", "pull_request", "workflow_dispatch"})
        self.assertEqual(events["push"]["branches"], ["main"])
        self.assertEqual(events["pull_request"]["branches"], ["main"])
        inputs = events["workflow_dispatch"]["inputs"]
        self.assertEqual(set(inputs["action"]["options"]), {"deploy", "rollback"})
        self.assertIs(inputs["allow_migration_rollback"]["default"], False)

    def test_ci_and_production_dependency_and_event_guards(self):
        jobs = read_workflow()["jobs"]
        self.assertEqual(set(jobs), {"validate", "build", "deploy"})
        self.assertNotIn("secrets.", yaml.safe_dump(jobs["validate"]))
        self.assertEqual(jobs["build"]["needs"], "validate")
        condition = jobs["build"]["if"]
        for key in ("refs/heads/main", "github.event_name == 'push'", "inputs.action == 'deploy'"):
            self.assertIn(key, condition)
        self.assertEqual(jobs["build"]["outputs"]["image_digest"], "${{ steps.build_image.outputs.image_digest }}")
        self.assertEqual(jobs["deploy"]["needs"], ["validate", "build"])
        condition = jobs["deploy"]["if"]
        for key in (
            "always()",
            "!cancelled()",
            "refs/heads/main",
            "github.event_name == 'push'",
            "inputs.action == 'deploy'",
            "inputs.action == 'rollback'",
            "needs.validate.result == 'success'",
            "needs.build.result == 'success'",
        ):
            self.assertIn(key, condition)

    def test_production_approval_and_concurrency(self):
        job = read_workflow()["jobs"]["deploy"]
        self.assertEqual(job["environment"], "production")
        self.assertEqual(job["concurrency"]["group"], "masterdb-production-deploy")
        self.assertIs(job["concurrency"]["cancel-in-progress"], False)
        steps = job["steps"]
        names = [s.get("name", "") for s in steps]
        gate = names.index("Fail closed if production approval gate is not configured")
        self.assertLess(gate, names.index("Install deployment tools (sshpass)"))
        self.assertLess(gate, names.index("Deploy MasterDB to VM"))
        self.assertLess(gate, names.index("Create production environment"))
        self.assertIn("environments/production", steps[gate]["run"])
        self.assertIn("required_reviewers", steps[gate]["run"])
        self.assertIn("raise SystemExit", steps[gate]["run"])
        self.assertIn("StrictHostKeyChecking yes", steps[names.index("Configure SSH connection")]["run"])
        self.assertIn("deploy-remote.sh", steps[names.index("Deploy MasterDB to VM")]["run"])
        self.assertNotIn("scripts/vm_deploy_rollback.sh", yaml.safe_dump(job))
        self.assertIn("umask 077", remote_script())

    def test_commit_and_trusted_registry_digest_verification(self):
        job = read_workflow()["jobs"]["deploy"]
        verify = next(s for s in job["steps"] if s.get("name") == "Verify published image and commit")
        self.assertEqual(job["env"]["IMAGE_DIGEST"], "${{ needs.build.outputs.image_digest }}")
        for token in ("git rev-parse HEAD", "imagetools inspect", 'test "$RESOLVED" = "$IMAGE_DIGEST"'):
            self.assertIn(token, verify["run"])
        self.assertIn("TRUSTED_PREFIX=", remote_script())

    def test_production_compose_generation_preserves_repository_mounts(self):
        steps = read_workflow()["jobs"]["deploy"]["steps"]
        step = next(s for s in steps if s.get("name") == "Generate production Compose file")
        code = step["run"].split("python3 - <<'PY'\n", 1)[1].split("\nPY", 1)[0]
        source = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "masterdb-deployment"
            stage.mkdir()
            result = subprocess.run(
                [sys.executable, "-c", code],
                cwd=ROOT,
                env=dict(os.environ, RUNNER_TEMP=tmp, TARGET_IMAGE=NEW_REF),
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            candidate = yaml.safe_load((stage / "docker-compose.yml").read_text())
            self.assertEqual(candidate["services"]["api"]["image"], NEW_REF)
            self.assertNotIn("build", candidate["services"]["api"])
            self.assertEqual(candidate["services"]["api"]["ports"], ["30308:8000"])
            self.assertEqual(candidate["services"]["api"]["volumes"], source["services"]["api"]["volumes"])
            self.assertEqual(candidate["services"]["postgres"], source["services"]["postgres"])
            self.assertEqual(candidate["volumes"], source["volumes"])

    def test_actual_approval_check_fails_closed(self):
        steps = read_workflow()["jobs"]["deploy"]["steps"]
        gate = next(s for s in steps if s.get("name") == "Fail closed if production approval gate is not configured")
