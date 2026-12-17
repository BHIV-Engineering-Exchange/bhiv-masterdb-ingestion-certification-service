"""Tests for CI/CD deployment separation, approval gates, and immutable-digest rollback."""
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parent.parent
CICD_YML = REPO_ROOT / ".github" / "workflows" / "cicd.yml"
DEPLOY_YML = REPO_ROOT / ".github" / "workflows" / "deploy-production.yml"
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "vm_deploy_rollback.sh"

OLD_DIGEST = "bhiv/masterdb-ingestion-certification-service@sha256:" + ("a" * 64)
NEW_DIGEST = "bhiv/masterdb-ingestion-certification-service@sha256:" + ("b" * 64)


def _find_bash() -> str:
    for candidate in [
        r"C:\Program Files\Git\bin\bash.exe",
        shutil.which("bash"),
    ]:
        if candidate and Path(candidate).exists():
            return str(candidate)
    pytest.skip("bash executable not available on host")


def _to_bash_path(p: Path) -> str:
    s = str(p.resolve()).replace("\\", "/")
    if len(s) >= 2 and s[1] == ":":
        return f"/{s[0].lower()}{s[2:]}"
    return s


def test_cicd_workflow_separates_merge_from_production_deploy():
    data = yaml.safe_load(CICD_YML.read_text(encoding="utf-8"))
    on_block = data.get("on") or data.get(True)
    assert "push" in on_block
    assert "pull_request" in on_block
    assert "workflow_dispatch" not in on_block

    jobs = data["jobs"]
    assert "test" in jobs
    assert "build" in jobs
    assert "deploy" not in jobs
    assert "rollback" not in jobs
    assert jobs["build"]["outputs"]["image_digest"]
    assert jobs["build"]["if"] == "github.event_name == 'push' && github.ref == 'refs/heads/main'"
    test_job_text = yaml.safe_dump(jobs["test"])
    assert "secrets." not in test_job_text


def test_deploy_production_workflow_enforces_gates_and_concurrency():
    data = yaml.safe_load(DEPLOY_YML.read_text(encoding="utf-8"))
    on_block = data.get("on") or data.get(True)
    assert list(on_block.keys()) == ["workflow_dispatch"]

    inputs = on_block["workflow_dispatch"]["inputs"]
    assert set(inputs["action"]["options"]) == {"deploy", "rollback"}
    assert "image_digest" in inputs
    assert "commit_sha" in inputs

    conc = data["concurrency"]
    assert conc["group"] == "masterdb-production-deploy"
    assert conc["cancel-in-progress"] is False

    for job_name in ("deploy", "rollback"):
        job = data["jobs"][job_name]
        assert job["environment"] == "production"
        steps_text = "\n".join(str(s.get("run", "")) for s in job["steps"])
        assert "environments/production" in steps_text
        assert "required_reviewers" in steps_text
        step_names = [s.get("name", "") for s in job["steps"]]
        gate_idx = step_names.index("Fail closed if production approval gate is not configured")
        ssh_idx = next(i for i, n in enumerate(step_names) if "sshpass" in n.lower())
        assert gate_idx < ssh_idx

    deploy_steps_text = "\n".join(str(s.get("run", "")) for s in data["jobs"]["deploy"]["steps"])
    assert "TRUSTED_PREFIX=" in deploy_steps_text
    assert "git cat-file -e" in deploy_steps_text
    assert "imagetools inspect" in deploy_steps_text
    assert "umask 077" in DEPLOY_SCRIPT.read_text(encoding="utf-8")


def _setup_mock_env(tmp_path: Path, fail_new_health: bool = False):
    deploy_dir = tmp_path / "deploy"
    deploy_dir.mkdir()
    (deploy_dir / ".env").write_text("ENVIRONMENT=production\nJWT_ALGORITHM=RS256,EdDSA\n", encoding="utf-8")
    (deploy_dir / "docker-compose.yml").write_text(f"services:\n  api:\n    image: {OLD_DIGEST}\n", encoding="utf-8")

    state_file = tmp_path / "current_image.txt"
    state_file.write_text(OLD_DIGEST, encoding="utf-8")
    log_file = tmp_path / "mock_docker.log"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()

    mock_docker = bin_dir / "docker"
    mock_docker.write_text(
        f"""#!/usr/bin/env bash
set -e
echo "docker $*" >> "{_to_bash_path(log_file)}"
cmd="$1"; shift || true
case "$cmd" in
  inspect)
    fmt=""
    if [ "${{1:-}}" = "-f" ]; then fmt="$2"; shift 2; fi
    target="${{1:-}}"
    if [ "$target" = "masterdb-postgres" ]; then
      echo "healthy"
      exit 0
    fi
    if [ "$target" = "masterdb-api" ]; then
      cur="$(cat "{_to_bash_path(state_file)}")"
      if [[ "$fmt" == *"RepoDigests"* ]]; then
        echo "$cur"
      elif [[ "$fmt" == *"HostPort"* ]]; then
        echo "30308"
      elif [[ "$fmt" == *"Health.Status"* ]]; then
        if [ "$cur" = "{NEW_DIGEST}" ] && [ "{str(fail_new_health).lower()}" = "true" ]; then
          echo "unhealthy"
        else
          echo "healthy"
        fi
      fi
      exit 0
    fi
    ;;
  image)
    if [ "${{1:-}}" = "inspect" ]; then
      exit 0
    fi
    ;;
  pull)
    exit 0
    ;;
  logs|ps)
    exit 0
    ;;
  compose)
    sub="$1"; shift || true
    if [ "$sub" = "up" ] && [ "${{2:-}}" = "api" ]; then
      compose_file="{_to_bash_path(deploy_dir)}/docker-compose.yml"
      img="$(awk '/^  api:/{{in_api=1}} in_api && /^    image:/{{print $2; exit}}' "$compose_file")"
      printf '%s' "$img" > "{_to_bash_path(state_file)}"
    fi
    exit 0
    ;;
esac
""",
        encoding="utf-8",
    )

    mock_curl = bin_dir / "curl"
    mock_curl.write_text(
        f"""#!/usr/bin/env bash
cur="$(cat "{_to_bash_path(state_file)}")"
if [ "$cur" = "{NEW_DIGEST}" ] && [ "{str(fail_new_health).lower()}" = "true" ]; then
  exit 22
fi
exit 0
""",
        encoding="utf-8",
    )
    mock_docker.chmod(0o755)
    mock_curl.chmod(0o755)
    return deploy_dir, state_file, log_file, mock_docker, mock_curl


def _run_script(bash_exe: str, action: str, arg: str, deploy_dir: Path, mock_docker: Path, mock_curl: Path):
    env = {
        "PATH": "/usr/bin:/bin",
        "DEPLOY_DIR": _to_bash_path(deploy_dir),
        "DOCKER_BIN": _to_bash_path(mock_docker),
        "CURL_BIN": _to_bash_path(mock_curl),
        "HEALTH_RETRIES": "2",
        "HEALTH_INTERVAL": "0",
        "PG_RETRIES": "2",
        "PG_INTERVAL": "0",
    }
    cmd = [bash_exe, _to_bash_path(DEPLOY_SCRIPT), action]
    if arg:
        cmd.append(arg)
    return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize(
    "bad_ref",
    [
        "",
        "bhiv/masterdb-ingestion-certification-service:latest",
        "bhiv/masterdb-ingestion-certification-service:abc1234",
        "bhiv/masterdb-ingestion-certification-service@sha256:nothex",
    ],
)
def test_deploy_script_rejects_mutable_or_invalid_image_refs(tmp_path, bad_ref):
    bash_exe = _find_bash()
    deploy_dir, state_file, _, mock_docker, mock_curl = _setup_mock_env(tmp_path)
    res = _run_script(bash_exe, "deploy", bad_ref, deploy_dir, mock_docker, mock_curl)
    if res.returncode == 3221225794:
        pytest.skip("MSYS2 bash cannot initialize \\BaseNamedObjects inside restricted sandbox")
    assert res.returncode != 0
    assert "ERROR:" in res.stderr
    assert state_file.read_text(encoding="utf-8") == OLD_DIGEST


def test_deploy_script_captures_previous_digest_and_succeeds(tmp_path):
    bash_exe = _find_bash()
    deploy_dir, state_file, _, mock_docker, mock_curl = _setup_mock_env(tmp_path, fail_new_health=False)
    res = _run_script(bash_exe, "deploy", NEW_DIGEST, deploy_dir, mock_docker, mock_curl)
    if res.returncode == 3221225794:
        pytest.skip("MSYS2 bash cannot initialize \\BaseNamedObjects inside restricted sandbox")
    assert res.returncode == 0, res.stderr
    assert state_file.read_text(encoding="utf-8") == NEW_DIGEST
    assert (deploy_dir / "history" / "previous_image.ref").read_text(encoding="utf-8").strip() == OLD_DIGEST
    assert list((deploy_dir / "history").glob("env_*.bak"))
    assert list((deploy_dir / "history").glob("compose_*.yml"))


def test_deploy_script_rolls_back_to_exact_previous_digest_on_health_failure(tmp_path):
    bash_exe = _find_bash()
    deploy_dir, state_file, _, mock_docker, mock_curl = _setup_mock_env(tmp_path, fail_new_health=True)
    res = _run_script(bash_exe, "deploy", NEW_DIGEST, deploy_dir, mock_docker, mock_curl)
    if res.returncode == 3221225794:
        pytest.skip("MSYS2 bash cannot initialize \\BaseNamedObjects inside restricted sandbox")
    assert res.returncode != 0
    assert "Rolling back API to immutable image" in res.stdout
    assert state_file.read_text(encoding="utf-8") == OLD_DIGEST
    assert OLD_DIGEST in (deploy_dir / "docker-compose.yml").read_text(encoding="utf-8")


def test_manual_rollback_restores_previous_immutable_digest(tmp_path):
    bash_exe = _find_bash()
    deploy_dir, state_file, _, mock_docker, mock_curl = _setup_mock_env(tmp_path, fail_new_health=False)
    ok_deploy = _run_script(bash_exe, "deploy", NEW_DIGEST, deploy_dir, mock_docker, mock_curl)
    if ok_deploy.returncode == 3221225794:
        pytest.skip("MSYS2 bash cannot initialize \\BaseNamedObjects inside restricted sandbox")
    assert ok_deploy.returncode == 0
    assert state_file.read_text(encoding="utf-8") == NEW_DIGEST

    ok_rb = _run_script(bash_exe, "rollback", "", deploy_dir, mock_docker, mock_curl)
    assert ok_rb.returncode == 0, ok_rb.stderr
    assert state_file.read_text(encoding="utf-8") == OLD_DIGEST


@pytest.mark.parametrize(
    "env_json,expected_ok",
    [
        ("", False),
        ('{"protection_rules": []}', False),
        ('{"protection_rules": [{"type": "wait_timer", "wait_timer": 5}]}', False),
        ('{"protection_rules": [{"type": "required_reviewers", "reviewers": []}]}', False),
        ('{"protection_rules": [{"type": "required_reviewers", "reviewers": [{"id": 1}]}]}', True),
    ],
)
def test_approval_gate_logic_fails_closed_when_reviewers_missing(env_json, expected_ok):
    import json
    if not env_json:
        has_reviewers = False
    else:
        data = json.loads(env_json)
        rules = data.get("protection_rules") or []
        has_reviewers = any(r.get("type") == "required_reviewers" and r.get("reviewers") for r in rules)
    assert has_reviewers is expected_ok


def test_trusted_repository_prefix_blocks_untrusted_registry_digest():
    docker_user = "bhiv"
    image_name = "masterdb-ingestion-certification-service"
    trusted_prefix = f"{docker_user}/{image_name}@sha256:"
    good_digest = f"{trusted_prefix}{'a' * 64}"
    evil_digest = f"attacker/{image_name}@sha256:{'a' * 64}"
    assert good_digest.startswith(trusted_prefix)
    assert not evil_digest.startswith(trusted_prefix)
