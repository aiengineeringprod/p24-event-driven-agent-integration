# Managed by projects/scripts/sync_project_ci.py; standalone at runtime.
"""Run isolated, fixture-only Compose checks without reading the local .env."""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import secrets
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def fixture_environment(example: str, compose: str, project_id: str) -> dict[str, str]:
    values = {}
    for line in example.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or not re.fullmatch(r"[A-Z][A-Z0-9_]*", key):
            raise ValueError("Unsupported .env.example assignment")
        values[key] = value
    required = set(re.findall(r"\$\{([A-Z][A-Z0-9_]*):\?", compose))
    if required - values.keys():
        raise ValueError(f"Required variables absent from .env.example: {sorted(required - values.keys())}")
    original = dict(values)
    for key in values:
        if key.startswith(("AZURE_", "OPENAI_COMPAT_")):
            values[key] = ""
        elif key.endswith(("_KEY", "_PASSWORD", "_TOKEN")):
            values[key] = secrets.token_hex(32)
    if "AUTH_KEYS" in values:
        identities = json.loads(original["AUTH_KEYS"])
        if project_id == "p47" and identities == {}:
            # P47 intentionally ships no principals; CI uses its documented development roles.
            identities = {"ci-admin": {"tenant_id": "acme", "caller": "ci-admin", "role": "admin"}}
        if not isinstance(identities, dict) or not identities:
            raise ValueError("AUTH_KEYS must define CI principals")
        generated = {}
        for key, identity in identities.items():
            matches = [name for name in original if original[name] == key and name.endswith("_KEY")]
            generated[values[matches[0]] if len(matches) == 1 else secrets.token_hex(32)] = identity
        values["AUTH_KEYS"] = json.dumps(generated, separators=(",", ":"))
    for key in values:
        if key.endswith("DATABASE_URL") and original.get("POSTGRES_PASSWORD"):
            values[key] = values[key].replace(original["POSTGRES_PASSWORD"], values["POSTGRES_PASSWORD"])
    values.update(MODEL_PROVIDER="fixture", EMBEDDING_PROVIDER="fixture", FIXTURE_MODE="true")
    if "BROKER" in values:
        values["BROKER"] = "postgres"
    if "RERANKER_PROVIDER" in values:
        values["RERANKER_PROVIDER"] = "fixture"
    return values


def browser_environment(config: dict, project_id: str, base_url: str, screenshots: Path) -> dict:
    env = dict(os.environ)
    prefix = project_id.upper()
    env[f"{prefix}_BASE_URL"] = base_url
    env[f"{prefix}_SCREENSHOT_DIR"] = str(screenshots)
    identities = json.loads(config["services"]["api"]["environment"]["AUTH_KEYS"])
    for key, identity in identities.items():
        if identity.get("tenant_id") != "learning-lab":
            continue
        role = identity.get("role")
        if role in {"operator", "steward"}:
            env[f"{prefix}_API_KEY"] = key
        if role == "operator":
            env[f"{prefix}_OPERATOR_KEY"] = key
        if role in {"approver", "steward"}:
            env[f"{prefix}_STEWARD_KEY"] = key
        if role == "reader":
            env[f"{prefix}_READER_KEY"] = key
    principals = [key for key, identity in identities.items()
                  if identity.get('tenant_id') == 'learning-lab' and identity.get('role') == 'producer']
    if not principals:
        raise ValueError('P24 browser scenarios require a producer principal')
    env[f"{prefix}_PRODUCER_KEY"] = principals[0]
    return env


def http_smoke(base_url: str, api_prefix: str = "") -> dict:
    deadline = time.monotonic() + 30
    while True:
        try:
            with urllib.request.urlopen(f"{base_url}{api_prefix}/health/ready", timeout=5) as response:
                ready = json.load(response)
            break
        except (urllib.error.URLError, TimeoutError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)
    if not isinstance(ready, dict) or not (
        ready.get("status") == "ready"
        or (ready.get("status") == "ok" and ready.get("database") == "ok")
        or ready.get("ready") is True
    ):
        raise ValueError("Readiness endpoint did not report ready")
    with urllib.request.urlopen(f"{base_url}/openapi.json", timeout=5) as response:
        schema = json.load(response)
    if (
        not isinstance(schema, dict) or not isinstance(schema.get("paths"), dict)
        or not schema["paths"] or not isinstance(schema.get("info"), dict)
        or not schema["info"].get("version")
    ):
        raise ValueError("OpenAPI schema has no versioned operations")
    with urllib.request.urlopen(f"{base_url}{api_prefix}/docs", timeout=5) as response:
        if b"swagger-ui" not in response.read().lower():
            raise ValueError("Swagger HTML was not served through the UI proxy")
    return {"readiness": ready, "openapi_paths": len(schema["paths"]), "swagger": "served"}


def test_services(config: dict) -> tuple[str, str]:
    def select(names: set[str]) -> str:
        found = names & config["services"].keys()
        if len(found) != 1:
            raise ValueError(f"Expected exactly one test service from {sorted(names)}")
        service = found.pop()
        if "test" not in config["services"][service].get("profiles", []):
            raise ValueError(f"{service} must use the test profile")
        return service
    return select({"tests", "api-tests", "backend-tests"}), select({"ui-tests", "frontend-tests"})


def verify(
    folder: Path, project_id: str, *, config_only: bool = False,
    browser: bool = False, api_prefix: str = "", output: Path | None = None,
) -> dict:
    if not re.fullmatch(r"p[0-9]{2}", project_id):
        raise ValueError("Expected a project ID such as p01")
    folder = folder.resolve()
    output = (output or folder / "ci-artifacts").resolve()
    output.mkdir(parents=True, exist_ok=True)
    namespace = f"ci-{project_id}-{secrets.token_hex(6)}"
    checks = ["compose_config"] if config_only else [
        "compose_config", "image_build", "backend_tests", "frontend_tests",
        "service_readiness", "http_smoke", *(["browser"] if browser else []),
    ]
    report = {
        "project": project_id, "namespace": namespace,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "environment": platform.platform(), "config_only": config_only,
        "model_provider": "fixture", "azure_calls": False,
        "checks": {name: {"status": "not_run"} for name in checks},
    }
    credentials = set()

    def redact(text: str) -> str:
        for credential in sorted(credentials, key=len, reverse=True):
            text = text.replace(credential, "[REDACTED]")
        return ANSI.sub("", text)

    def result(name: str, passed: bool, **details) -> bool:
        report["checks"][name] = {"status": "passed" if passed else "failed", **details}
        print(f"{project_id} {name}: {report['checks'][name]['status']}", flush=True)
        return passed

    with tempfile.TemporaryDirectory(prefix=f"{namespace}-") as temporary:
        started = False
        current = "compose_config"
        compose = []
        env = dict(os.environ)

        def run(name: str, command: list[str], timeout: int, *, cwd=folder, command_env=None) -> bool:
            nonlocal current
            current = name
            start = time.monotonic()
            completed = subprocess.run(
                command, cwd=cwd, env=command_env or env,
                capture_output=True, text=True, timeout=timeout, check=False,
            )
            text = redact(completed.stdout + completed.stderr)
            (output / f"{name}.log").write_text(text)
            counts = re.findall(r"\b(\d+) passed\b", text)
            passed = completed.returncode == 0
            if name in {"backend_tests", "frontend_tests", "browser"}:
                passed = passed and bool(counts) and int(counts[-1]) > 0
            if not passed:
                print(text[-3000:], flush=True)
            return result(
                name, passed, exit_code=completed.returncode,
                seconds=round(time.monotonic() - start, 3),
                tests_passed=int(counts[-1]) if counts else None,
            )

        try:
            source = (folder / "compose.yaml").read_text()
            env_files = re.findall(r"^\s+env_file\s*:\s*(.+)$", source, re.MULTILINE)
            if any(value != "${APP_ENV_FILE:-.env}" for value in env_files):
                raise ValueError("Service env_file must use APP_ENV_FILE so CI cannot load a local .env")
            values = fixture_environment((folder / ".env.example").read_text(), source, project_id)
            credentials.update(value for key, value in values.items() if key.endswith(("_KEY", "_PASSWORD", "_TOKEN")) and value)
            if "AUTH_KEYS" in values:
                credentials.update(json.loads(values["AUTH_KEYS"]))
            for key in set(values) | set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)", source)):
                env.pop(key, None)
            env_file = Path(temporary) / "fixture.env"
            env_file.write_text("".join(f"{key}={value}\n" for key, value in values.items()))
            env_file.chmod(0o600)
            env["APP_ENV_FILE"] = str(env_file)
            compose = [
                "docker", "compose", "--env-file", str(env_file),
                "--project-name", namespace, "--profile", "test",
            ]
            commit = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=folder,
                capture_output=True, text=True, check=True,
            )
            report["git_commit"] = commit.stdout.strip()
            worktree = subprocess.run(
                ["git", "status", "--porcelain"], cwd=folder,
                capture_output=True, text=True, check=True,
            )
            report["clean_checkout"] = not bool(worktree.stdout.strip())
            completed = subprocess.run(
                [*compose, "config", "--format", "json"], cwd=folder, env=env,
                capture_output=True, text=True, timeout=60, check=False,
            )
            if completed.returncode:
                (output / "compose_config.log").write_text(redact(completed.stderr))
                result("compose_config", False, reason="compose_config_rejected")
                return report
            config = json.loads(completed.stdout)
            if not {"api", "ui", "db"} <= config["services"].keys():
                raise ValueError("Compose must define api, ui and db services")
            if config["services"]["api"].get("environment", {}).get("POSTGRES_ADMIN_PASSWORD"):
                raise ValueError("The API must not receive the PostgreSQL administrator password")
            backend, frontend = test_services(config)
            report["test_services"] = {"backend": backend, "frontend": frontend}
            result("compose_config", True)
            if config_only:
                return report
            started = True
            if not run("image_build", [*compose, "build"], 1200):
                return report
            run("backend_tests", [*compose, "run", "--rm", backend], 600)
            run("frontend_tests", [*compose, "run", "--rm", frontend], 600)
            services = [name for name in ("db", "api", "ui", "tracing") if name in config["services"]]
            if not run(
                "service_readiness",
                [*compose, "up", "--detach", "--wait", "--wait-timeout", "180", *services], 240,
            ):
                return report
            current = "http_smoke"
            port = config["services"]["ui"]["ports"][0]["published"]
            base_url = f"http://127.0.0.1:{port}"
            result("http_smoke", True, **http_smoke(base_url, api_prefix))
            if browser:
                current = "browser"
                screenshots = output / "screenshots"
                screenshots.mkdir(exist_ok=True)
                cli = folder / "frontend/node_modules/@playwright/test/cli.js"
                if not cli.is_file():
                    raise ValueError("Playwright dependency missing; run npm ci in frontend")
                run(
                    "browser", ["node", str(cli), "test"], 300, cwd=folder / "frontend",
                    command_env=browser_environment(config, project_id, base_url, screenshots),
                )
            return report
        except (OSError, ValueError, subprocess.SubprocessError, urllib.error.URLError, TimeoutError) as exc:
            result(current, False, reason=type(exc).__name__)
            (output / f"{current}.log").write_text(redact(str(exc)) + "\n")
            print(f"{project_id}: {redact(str(exc))}", flush=True)
            return report
        finally:
            if started:
                try:
                    run("cleanup", [*compose, "down", "--volumes", "--remove-orphans"], 120)
                except (OSError, subprocess.SubprocessError) as exc:
                    result("cleanup", False, reason=type(exc).__name__)
            for check in checks:
                if report["checks"][check]["status"] == "not_run":
                    report["checks"][check] = {"status": "blocked", "reason": "prerequisite_failed"}
            report["status"] = "passed" if all(
                item["status"] == "passed" for item in report["checks"].values()
            ) else "failed"
            (output / "results.json").write_text(json.dumps(report, indent=2) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--api-prefix", default="")
    parser.add_argument("--config-only", action="store_true")
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    report = verify(
        Path.cwd(), args.project_id, config_only=args.config_only,
        browser=args.browser, api_prefix=args.api_prefix,
    )
    if report["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
