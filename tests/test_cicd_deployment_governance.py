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
MOCK_DOCKER = r'''
import json, os, sys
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
            out(json.dumps([{"Type":"volume","Destination":"/var/lib/postgresql/data","Name":"masterdb_postgres_data"}]))
        out(s["pg_id"] if ".Id" in fmt else s["pg_health"])
    if target == "masterdb-api":
        if ".Config.Env" in fmt:
            out(json.dumps(["MASTERDB_DATABASE_URL=" + s["db_url"]]))
        if ".Mounts" in fmt:
            out(json.dumps([{"Type":"volume","Destination":"/app/datasets","Name":"masterdb_datasets"}]))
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
elif a[0] == "exec":
    assert a[1:4] == ["-i", "masterdb-postgres", "sh"]
    assert "pg_dump --schema-only --no-password" in a[-1]
    db_url = sys.stdin.read().strip()
    if db_url != s["db_url"]:
        sys.exit(1)
    if s["fail_schema_dump"] or (s["fail_schema_after_start"] and s["candidate_attempted"]):
        sys.exit(1)
    s["dump_count"] += 1
    save()
    print(r"\restrict " + str(s["dump_count"]))
    print(s["schema"])
    print(r"\unrestrict " + str(s["dump_count"]))
    sys.exit(0)
elif a[0] == "tag":
    s["images"][a[2]] = a[1]
    save()
    sys.exit(0)
elif a[0] == "pull":
    s["images"][a[1]] = s["new_id"]
    save()
    sys.exit(0)
elif a[0] == "compose":
    def db_from_env():
        path = Path(a[a.index("--env-file") + 1])
        raw = next((line.split("=", 1)[1] for line in path.read_text().splitlines()
                    if line.startswith("MASTERDB_DATABASE_URL=")), "")
        if raw.startswith("'") and raw.endswith("'"):
            raw = raw[1:-1].replace("\\'", "'")
        return raw
    if "config" in a:
        if "--format" in a:
            if s["fail_config"]:
                sys.exit(1)
            config = {"services":{
                "api":{"image":s["new_ref"],"container_name":"masterdb-api",
                       "environment":{"MASTERDB_DATABASE_URL":s["candidate_db_url"] if s["candidate_db_url"] is not None else db_from_env()},
                       "ports":[{"published":"30308","target":8000}],
                       "volumes":[{"type":"volume","source":"masterdb_datasets","target":"/app/datasets"}]},
                "postgres":{"volumes":[{"type":"volume","source":"masterdb_postgres_data","target":"/var/lib/postgresql/data"}]}
                },"volumes":{"masterdb_postgres_data":{"name":"masterdb_postgres_data"},
                              "masterdb_datasets":{"name":s["candidate_volume"]}}}
            out(json.dumps(config))
        sys.exit(1 if s["fail_active_config"] else 0)
    if "up" in a and a[-1] == "api":
        assert "--no-deps" in a and "--pull" in a and "--no-build" in a
        files = [a[i+1] for i,v in enumerate(a) if v=="-f"]
        import re
        ref = re.search(r'image: "?([^"\s]+)', Path(files[-1]).read_text()).group(1)
        desired = s["images"][ref]
        if desired == s["new_id"]:
            s["candidate_attempted"] = True
            if s["schema_change_on_start"]:
                s["schema"] = "CREATE TABLE changed_schema(id bigint);"
        if s["fail_start"] and desired == s["new_id"]:
            s["api_exists"] = False
            save()
            sys.exit(1)
        s["current"] = desired
        s["db_url"] = db_from_env()
        s["api_exists"] = True
        save()
        sys.exit(0)
sys.exit(1)
'''

MOCK_CURL = r'''
import json, os, sys
from pathlib import Path
s = json.loads(Path(os.environ["MOCK_STATE"]).read_text())
with open(os.environ["MOCK_LOG"], "a") as f:
    f.write("curl " + " ".join(sys.argv[1:]) + "\n")
if s["fail_ready"] and s["current"] == s["new_id"] and sys.argv[-1].endswith("/ready"):
    print("503")
    sys.exit(22)
print("200")
'''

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
        self.assertEqual(set(inputs), {"action"})

    def test_ci_and_production_dependency_and_event_guards(self):
        jobs = read_workflow()["jobs"]
        self.assertEqual(set(jobs), {"validate", "build", "deploy"})
        self.assertNotIn("secrets.", yaml.safe_dump(jobs["validate"]))
        build_pr = next(s for s in jobs["validate"]["steps"]
                        if s.get("name") == "Validate Docker image build on pull requests")
        self.assertEqual(build_pr["if"], "github.event_name == 'pull_request'")
        self.assertNotIn("--push", build_pr["run"])
        self.assertEqual(jobs["build"]["needs"], "validate")
        condition = jobs["build"]["if"]
        for key in ("refs/heads/main", "github.event_name == 'push'", "inputs.action == 'deploy'"):
            self.assertIn(key, condition)
        self.assertEqual(jobs["build"]["outputs"]["image_digest"], "${{ steps.build_image.outputs.image_digest }}")
        self.assertEqual(jobs["deploy"]["needs"], ["validate", "build"])
        condition = jobs["deploy"]["if"]
        for key in ("always()", "!cancelled()", "refs/heads/main",
                    "github.event_name == 'push'", "inputs.action == 'deploy'",
                    "inputs.action == 'rollback'", "needs.validate.result == 'success'",
                    "needs.build.result == 'success'"):
            self.assertIn(key, condition)

    def test_direct_production_deployment_and_concurrency(self):
        job = read_workflow()["jobs"]["deploy"]
        self.assertEqual(job["environment"], "production")
        self.assertEqual(job["concurrency"]["group"], "masterdb-production-deploy")
        self.assertIs(job["concurrency"]["cancel-in-progress"], False)
        steps = job["steps"]
        names = [s.get("name", "") for s in steps]
        self.assertNotIn("Fail closed if production approval gate is not configured", names)
        self.assertNotIn("required_reviewers", yaml.safe_dump(job))
        self.assertNotIn("environments/production", yaml.safe_dump(job))
        validate = names.index("Validate production secrets and selected action")
        self.assertLess(validate, names.index("Install deployment tools (sshpass)"))
        self.assertLess(validate, names.index("Deploy MasterDB to VM"))
        self.assertNotIn("Create production environment", names)
        self.assertNotIn("secrets.MASTERDB_ENV_FILE", yaml.safe_dump(job))
        self.assertNotIn("secrets.POSTGRES_PASSWORD", yaml.safe_dump(job))
        archive = steps[names.index("Create deployment archive")]["run"]
        self.assertNotIn(" .env ", archive)
        self.assertIn("StrictHostKeyChecking accept-new", steps[names.index("Configure SSH connection")]["run"])
        self.assertNotIn("VM_SSH_KNOWN_HOSTS", yaml.safe_dump(job))
        self.assertIn("deploy-remote.sh", steps[names.index("Deploy MasterDB to VM")]["run"])
        self.assertNotIn("scripts/vm_deploy_rollback.sh", yaml.safe_dump(job))
        self.assertIn("umask 077", remote_script())

    @unittest.skipUnless(shutil.which("ssh"), "OpenSSH needed")
    def test_ssh_configuration_without_known_hosts_secret(self):
        job = read_workflow()["jobs"]["deploy"]
        step = next(s for s in job["steps"] if s.get("name") == "Configure SSH connection")
        with tempfile.TemporaryDirectory() as home:
            env = dict(os.environ, HOME=home, VM_IP="example.invalid",
                       VM_PORT="2222", VM_USERNAME="test")
            env.pop("VM_SSH_KNOWN_HOSTS", None)
            result = subprocess.run(["bash", "-c", step["run"]], env=env,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            config = Path(home) / ".ssh/masterdb_config"
            hosts = Path(home) / ".ssh/masterdb_known_hosts"
            self.assertEqual(hosts.read_text(), "")
            self.assertEqual(hosts.stat().st_mode & 0o777, 0o600)
            self.assertEqual(config.stat().st_mode & 0o777, 0o600)
            result = subprocess.run(["ssh", "-G", "-F", str(config), "masterdb-production"],
                                    env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("stricthostkeychecking accept-new", result.stdout)
            self.assertIn("hostname example.invalid", result.stdout)
            self.assertIn("port 2222", result.stdout)

    def test_commit_and_trusted_registry_digest_verification(self):
        job = read_workflow()["jobs"]["deploy"]
        verify = next(s for s in job["steps"] if s.get("name") == "Verify published image and commit")
        self.assertEqual(job["env"]["IMAGE_DIGEST"], "${{ needs.build.outputs.image_digest }}")
        for token in ("git rev-parse HEAD", "imagetools inspect", 'test "$RESOLVED" = "$IMAGE_DIGEST"'):
            self.assertIn(token, verify["run"])
        self.assertIn('TRUSTED_PREFIX=', remote_script())

    def test_production_compose_generation_preserves_repository_mounts(self):
        steps = read_workflow()["jobs"]["deploy"]["steps"]
        step = next(s for s in steps if s.get("name") == "Generate production Compose file")
        code = step["run"].split("python3 - <<'PY'\n", 1)[1].split("\nPY", 1)[0]
        source = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "masterdb-deployment"
            stage.mkdir()
            result = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                env=dict(os.environ, RUNNER_TEMP=tmp, TARGET_IMAGE=NEW_REF), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            candidate = yaml.safe_load((stage / "docker-compose.yml").read_text())
            self.assertEqual(candidate["services"]["api"]["image"], NEW_REF)
            self.assertNotIn("build", candidate["services"]["api"])
            self.assertEqual(candidate["services"]["api"]["ports"], ["30308:8000"])
            self.assertEqual(candidate["services"]["api"]["volumes"], source["services"]["api"]["volumes"])
            self.assertEqual(candidate["services"]["postgres"], source["services"]["postgres"])
            self.assertEqual(candidate["volumes"], source["volumes"])

    def test_push_deploy_works_without_reviewer_approval(self):
        job = read_workflow()["jobs"]["deploy"]
        step = next(s for s in job["steps"] if s.get("name") == "Validate production secrets and selected action")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "github.env"
            env = dict(os.environ, GITHUB_ENV=str(output), GITHUB_SHA="a" * 40,
                       GITHUB_RUN_ID="123", VM_IP="example.invalid", VM_PORT="22",
                       VM_USERNAME="test", VM_PASSWORD="dummy",
                       VM_APP_DIR="MASTERDB", DOCKER_USERNAME="bhiv", DOCKER_PASSWORD="dummy",
                       SHORT_SHA="a" * 7, IMAGE_DIGEST=NEW_ID,
                       RELEASE_TAG="a" * 40 + "-123-1", REQUESTED_ACTION="")
            env.pop("VM_SSH_KNOWN_HOSTS", None)
            result = subprocess.run(["bash", "-c", step["run"]], env=env,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(output.read_text(), "ACTION=deploy\n")
            self.assertNotIn("APPROVED_ROLLBACK", yaml.safe_dump(job))
            self.assertNotIn("MASTERDB_AUTO_ROLLBACK", yaml.safe_dump(job))
            output.unlink()
            result = subprocess.run(["bash", "-c", step["run"]],
                                    env=dict(env, REQUESTED_ACTION="rollback"),
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(output.read_text(), "ACTION=rollback\n")


@unittest.skipUnless(shutil.which("bash") and shutil.which("flock"), "Linux Bash/flock needed")
class TestVMDeployment(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.deploy = self.root / "MASTERDB"
        self.deploy.mkdir()
        self.stage = self.root / "stage"
        self.stage.mkdir()
        self.staged = self.stage / ".env"
        (self.stage / "docker-compose.yml").write_text(f"services:\n  api:\n    image: {NEW_REF}\n")
        with tarfile.open(self.stage / "deployment.tar.gz", "w:gz") as bundle:
            bundle.add(self.stage / "docker-compose.yml", arcname="docker-compose.yml")
        self.script = self.root / "deploy-remote.sh"
        self.script.write_text(remote_script())
        self.original_env = "CONFIG=old\nPOSTGRES_DB=masterdb\nMASTERDB_DATABASE_URL=postgresql://old:stale@old-db:5432/old\n"
        (self.deploy / ".env").write_text(self.original_env)
        (self.deploy / "docker-compose.yml").write_text("services:\n  api:\n    image: bhiv/masterdb:old\n")
        self.state = self.root / "state.json"
        self.log = self.root / "docker.log"
        self.state.write_text(json.dumps({
            "current": OLD_ID, "new_id": NEW_ID, "pg_id": "pg-original",
            "pg_health": "healthy", "api_exists": True, "images": {},
            "fail_health": False, "fail_ready": False,
            "fail_config": False, "fail_active_config": False, "fail_start": False,
            "new_ref": NEW_REF, "db_url": DB_URL, "candidate_db_url": None,
            "candidate_volume": "masterdb_datasets",
            "schema": "CREATE TABLE example(id integer);", "dump_count": 0,
            "fail_schema_dump": False, "fail_schema_after_start": False,
            "schema_change_on_start": False, "candidate_attempted": False,
        }))
        self.log.touch()
        for name, code in (("docker", MOCK_DOCKER), ("curl", MOCK_CURL)):
            file = self.root / name
            file.write_text("#!" + sys.executable + "\n" + code)
            file.chmod(0o755)
        self.env = dict(os.environ,
                        DEPLOY_DIR=str(self.deploy),
                        DOCKER_USERNAME=NAMESPACE,
                        IMAGE_NAME=IMAGE,
                        DOCKER_BIN=str(self.root / "docker"),
                        CURL_BIN=str(self.root / "curl"),
                        MOCK_STATE=str(self.state),
                        MOCK_LOG=str(self.log),
                        HEALTH_RETRIES="2", HEALTH_INTERVAL="0")

    def modify_state(self, **kwargs):
        data = json.loads(self.state.read_text())
        data.update(kwargs)
        self.state.write_text(json.dumps(data))

    def run_deploy(self, action="deploy", ref=NEW_REF):
        return subprocess.run(
            ["bash", str(self.script), action, ref, str(self.stage)],
            env=self.env, text=True, capture_output=True, timeout=30,
        )

    def check_state(self, image, config):
        data = json.loads(self.state.read_text())
        self.assertEqual(data["current"], image)
        self.assertEqual(data["pg_id"], "pg-original")
        env_text = (self.deploy / ".env").read_text()
        self.assertIn("CONFIG=old\n", env_text)
        self.assertIn("POSTGRES_DB=masterdb\n", env_text)
        if config == "original":
            self.assertEqual(env_text, self.original_env)
        else:
            self.assertIn("MASTERDB_DATABASE_URL='" + data["db_url"].replace("'", "\\'") + "'\n", env_text)
            self.assertEqual(data["db_url"], DB_URL)
            self.assertEqual(env_text.count("MASTERDB_DATABASE_URL="), 1)
        for line in self.log.read_text().splitlines():
            if line.startswith("docker compose") and " up " in line:
                self.assertTrue(line.endswith(" api"))
                self.assertIn("--no-deps", line)
            self.assertNotIn(" down ", line)
            self.assertNotIn(" volume rm ", line)

    def test_invalid_mutable_and_untrusted_images_rejected(self):
        for ref in ("", f"{NAMESPACE}/{IMAGE}:latest", f"{NAMESPACE}/{IMAGE}:abc1234",
                    f"{NAMESPACE}/{IMAGE}@sha256:nothex", "attacker/" + NEW_REF.split("/", 1)[1]):
            with self.subTest(ref=ref):
                result = self.run_deploy(ref=ref)
                self.assertNotEqual(result.returncode, 0)
                self.check_state(OLD_ID, "original")
        self.assertEqual(self.log.read_text(), "")

    def test_deploy_success_backs_up_old_config_and_exact_image(self):
        result = self.run_deploy()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.check_state(NEW_ID, "preserved")
        snapshot = self.deploy / (self.deploy / "history/previous_release").read_text().strip()
        self.assertEqual((snapshot / "image.id").read_text().strip(), OLD_ID)
        self.assertRegex((snapshot / "schema.sha256").read_text().strip(), r"^[a-f0-9]{64}$")
        self.assertEqual((snapshot / ".env.original").read_text(), self.original_env)
        self.assertIn("MASTERDB_DATABASE_URL='" + DB_URL + "'", (snapshot / ".env").read_text())
        self.assertEqual((snapshot / ".env").stat().st_mode & 0o777, 0o600)
        self.assertIn("/health", self.log.read_text())
        self.assertIn("/ready", self.log.read_text())

    def test_automatic_rollback_on_unhealthy_api(self):
        self.modify_state(fail_health=True)
        result = self.run_deploy()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Automatic rollback successful", result.stdout)
        self.check_state(OLD_ID, "preserved")

    def test_automatic_rollback_on_readiness_failure(self):
        self.modify_state(fail_ready=True)
        result = self.run_deploy()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Automatic rollback successful", result.stdout)
        self.check_state(OLD_ID, "preserved")

    def test_automatic_rollback_on_compose_start_failure(self):
        self.modify_state(fail_start=True)
        result = self.run_deploy()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Automatic rollback successful", result.stdout)
        self.check_state(OLD_ID, "preserved")

    def test_schema_change_blocks_automatic_and_manual_rollback(self):
        self.modify_state(fail_ready=True, schema_change_on_start=True)
        result = self.run_deploy()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("database schema differs from baseline", result.stderr)
        self.assertNotIn("Automatic rollback successful", result.stdout)
        self.check_state(NEW_ID, "preserved")
        result = self.run_deploy(action="rollback", ref="")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("database schema differs from baseline", result.stderr)
        self.check_state(NEW_ID, "preserved")

    def test_missing_schema_baseline_blocks_manual_rollback(self):
        result = self.run_deploy()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        snapshot = self.deploy / (self.deploy / "history/previous_release").read_text().strip()
        (snapshot / "schema.sha256").unlink()
        result = self.run_deploy(action="rollback", ref="")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no baseline schema fingerprint", result.stderr)
        self.check_state(NEW_ID, "preserved")

    def test_schema_dump_failure_blocks_deploy_before_api_replacement(self):
        self.modify_state(fail_schema_dump=True)
        result = self.run_deploy()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Schema check failed before deployment", result.stderr)
        self.check_state(OLD_ID, "original")
        self.assertNotIn(" up ", self.log.read_text())
        self.assertNotIn(DB_URL, result.stdout + result.stderr + self.log.read_text())

    def test_schema_dump_failure_after_start_withholds_rollback(self):
        self.modify_state(fail_ready=True, fail_schema_after_start=True)
        result = self.run_deploy()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("database compatibility check failed", result.stderr)
        self.check_state(NEW_ID, "preserved")

    def test_changed_live_db_config_blocks_manual_rollback(self):
        result = self.run_deploy()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        env_file = self.deploy / ".env"
        env_file.write_text(env_file.read_text().replace("@postgres:", "@new-db:"))
        result = self.run_deploy(action="rollback", ref="")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("active database configuration differs from snapshot", result.stderr)

    def test_manual_rollback_verifies_image_identity(self):
        result = self.run_deploy()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        snapshot = self.deploy / (self.deploy / "history/previous_release").read_text().strip()
        ref = (snapshot / "image.ref").read_text().strip()
        self.modify_state(images={NEW_REF: NEW_ID, ref: NEW_ID})
        result = self.run_deploy(action="rollback", ref="")
        self.assertNotEqual(result.returncode, 0)
        self.check_state(NEW_ID, "preserved")

    def test_bad_compose_leaves_old_config_and_api(self):
        self.modify_state(fail_config=True)
        result = self.run_deploy()
        self.assertNotEqual(result.returncode, 0)
        self.check_state(OLD_ID, "original")
        self.assertFalse((self.deploy / "history/previous_release").exists())

    def test_active_config_failure_restores_files_without_schema_approval(self):
        self.modify_state(fail_active_config=True)
        result = self.run_deploy()
        self.assertNotEqual(result.returncode, 0)
        self.check_state(OLD_ID, "original")
        self.assertFalse((self.deploy / "history/previous_release").exists())
        self.assertFalse((self.deploy / "docker-compose.release.yml").exists())

    def test_database_identity_change_fails_closed(self):
        self.modify_state(candidate_db_url="postgresql://masterdb:dummy@different-db:5432/masterdb")
        result = self.run_deploy()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not preserve the live DB URL", result.stderr)
        self.check_state(OLD_ID, "original")
        self.assertNotIn("docker pull ", self.log.read_text())

    def test_external_database_preserved_even_when_vm_env_has_stale_url(self):
        external = "postgresql://live:dummy%40%24@database.example.invalid:5433/production?sslmode=require"
        self.modify_state(db_url=external)
        result = self.run_deploy()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        current = json.loads(self.state.read_text())
        self.assertEqual(current["db_url"], external)
        self.assertEqual(current["pg_id"], "pg-original")
        self.assertIn("MASTERDB_DATABASE_URL='" + external + "'", (self.deploy / ".env").read_text())
        self.assertNotIn(external, result.stdout + result.stderr)
        result = self.run_deploy(action="rollback", ref="")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(self.state.read_text())["db_url"], external)

    def test_missing_live_db_url_stops_before_changes(self):
        self.modify_state(db_url="")
        result = self.run_deploy()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No valid PostgreSQL URL", result.stderr)
        self.check_state(OLD_ID, "original")
        self.assertNotIn("docker pull ", self.log.read_text())

    def test_existing_volume_change_fails_closed(self):
        self.modify_state(candidate_volume="new_empty_volume")
        result = self.run_deploy()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("existing API data mount", result.stderr)
        self.check_state(OLD_ID, "original")
        self.assertNotIn("docker pull ", self.log.read_text())

    def test_unhealthy_postgres_blocks_before_replacing_api(self):
        self.modify_state(pg_health="unhealthy")
        result = self.run_deploy()
        self.assertNotEqual(result.returncode, 0)
        self.check_state(OLD_ID, "original")
        self.assertNotIn("docker pull ", self.log.read_text())

if __name__ == "__main__":
    unittest.main()
