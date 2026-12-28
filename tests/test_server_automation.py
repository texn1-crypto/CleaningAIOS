from __future__ import annotations

import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_server_shell_scripts_are_syntactically_valid() -> None:
    scripts = [
        ROOT / "scripts" / "deploy_server.sh",
        ROOT / "scripts" / "server_watchdog.sh",
        ROOT / "scripts" / "install_server_watchdog.sh",
    ]
    for script in scripts:
        subprocess.run(["bash", "-n", str(script)], check=True)


def test_deploy_requires_ci_main_and_pinned_host_identity() -> None:
    workflow = (ROOT / ".github" / "workflows" / "deploy-production.yml").read_text()
    assert 'workflows: ["CI"]' in workflow
    assert "workflow_run.conclusion == 'success'" in workflow
    assert "workflow_run.head_branch == 'main'" in workflow
    assert "workflow_dispatch" not in workflow
    assert "PRODUCTION_SSH_KNOWN_HOSTS" in workflow
    assert "StrictHostKeyChecking=yes" in workflow
    assert "environment: production" in workflow
    assert "PRODUCTION_COMPANY_PHONE" in workflow
    assert "remote_business_config" in workflow


def test_watchdog_repairs_runtime_without_updating_code() -> None:
    watchdog = (ROOT / "scripts" / "server_watchdog.sh").read_text()
    assert "--no-build" in watchdog
    assert "git pull" not in watchdog
    assert "git checkout" not in watchdog


def test_watchdog_skips_during_an_active_deployment() -> None:
    watchdog = (ROOT / "scripts" / "server_watchdog.sh").read_text()
    assert 'lock_path="/tmp/cleaningaios-deploy-$(id -u).lock"' in watchdog
    assert "flock -n 9" in watchdog
    assert "watchdog_skipped=deployment_in_progress" in watchdog


def test_deploy_waits_for_watchdog_and_fails_closed(tmp_path: Path) -> None:
    deploy = (ROOT / "scripts" / "deploy_server.sh").read_text()
    watchdog = (ROOT / "scripts" / "server_watchdog.sh").read_text()
    shared = 'lock_path="/tmp/cleaningaios-deploy-$(id -u).lock"'
    assert shared in deploy and shared in watchdog
    lock_block = deploy[deploy.index(shared) + len(shared):deploy.index("worker_replicas=")]
    assert deploy.index(shared) < deploy.index("git_safe status") < deploy.index("pg_dump")
    assert len(lock_block.strip().splitlines()) == 3

    # Execute just the acquisition and config check. Never invoke sudo, SSH or Docker.
    def run(lock_status: int) -> subprocess.CompletedProcess[str]:
        script = """
        lock_path=./test.lock
        BUSINESS_CONFIG_PATH=./business.env
        lock_status=$1
        flock() { echo "$*"; return "$lock_status"; }
        """ + lock_block + '\necho acquired\n'
        return subprocess.run(
            ["bash", "-euc", script, "lock-test", str(lock_status)],
            cwd=tmp_path, capture_output=True, text=True, timeout=5,
        )

    failed = run(1)
    assert failed.returncode == 3
    assert failed.stdout.strip() == "-w 120 9"
    assert "deployment/watchdog lock" in failed.stderr
    assert run(0).returncode == 2  # config disappeared during the wait
    (tmp_path / "business.env").touch()
    success = run(0)
    assert success.returncode == 0
    assert success.stdout.splitlines() == ["-w 120 9", "acquired"]


def test_deploy_is_exact_release_and_refuses_dirty_checkout() -> None:
    deploy = (ROOT / "scripts" / "deploy_server.sh").read_text()
    assert 'TARGET_SHA" != "$remote_main' in deploy
    assert 'deploy_ref="refs/cleaningaios/deploy/main"' in deploy
    assert '"refs/heads/main:$deploy_ref"' in deploy
    assert 'rev-parse "$deploy_ref^{commit}"' in deploy
    assert "git_safe status --porcelain" in deploy
    assert "Production checkout contains local changes; deployment refused" in deploy
    assert "telegram_getme=ok" in deploy
    assert "cleaningaios-model-pull" in deploy
    assert "cleanup_model_pull_network" in deploy
    assert 'docker network connect "$model_pull_network" "$ollama_container"' in deploy
    assert 'docker network rm "$model_pull_network"' in deploy
    assert "web worker scheduler migrate bot" in deploy
    assert "BUSINESS_CONFIG_PATH" in deploy
    assert "python -m app.business_policy" in deploy
    assert deploy.index('TARGET_SHA" != "$remote_main') < deploy.index(
        'python3 - ".env" "$BUSINESS_CONFIG_PATH"'
    )


def test_release_provenance_is_injected_and_reported() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text()
    compose = (ROOT / "docker-compose.yml").read_text()
    main = (ROOT / "app" / "main.py").read_text()
    assert "ARG RELEASE_SHA=development" in dockerfile
    assert "RELEASE_SHA: ${RELEASE_SHA:-development}" in compose
    assert '"release_sha": settings.release_sha' in main


def test_openjarvis_is_bounded_for_the_production_vm() -> None:
    compose = (ROOT / "docker-compose.yml").read_text()
    client = (ROOT / "app" / "openjarvis_client.py").read_text()
    assert 'OLLAMA_MAX_LOADED_MODELS: "1"' in compose
    assert 'OLLAMA_NUM_PARALLEL: "1"' in compose
    assert 'JARVIS_NUM_CTX: "4096"' in compose
    assert '"max_tokens": 512' in client


def test_bot_openjarvis_route_preserves_isolated_default_and_allows_local_override() -> None:
    compose = (ROOT / "docker-compose.yml").read_text()
    example = (ROOT / ".env.example").read_text()

    assert (
        "OPENJARVIS_BASE_URL: "
        "${BOT_OPENJARVIS_BASE_URL:-http://openjarvis:8011}"
    ) in compose
    assert "BOT_OPENJARVIS_BASE_URL=" in example
