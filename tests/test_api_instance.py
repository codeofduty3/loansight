"""The API instance's first-boot script (infra/templates/api-cloud-init.sh.tftpl), rendered here
with placeholder values: the shell parses, the Compose file and Caddyfile route the API and the
app, and write_app_secrets.py writes the app's secrets.toml and Caddy's gate hashes."""

import gzip
import json
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "infra/templates/api-cloud-init.sh.tftpl"
VALUES = {
    "region": "us-east-1",
    "ecr_registry": "123.dkr.ecr.us-east-1.amazonaws.com",
    "ecr_repository": "123.dkr.ecr.us-east-1.amazonaws.com/loansight-api",
    "ecr_app_repository": "123.dkr.ecr.us-east-1.amazonaws.com/loansight-app",
    "bucket": "bucket",
    "data_prefix": "loansight",
    "production_host": "api.example.test",
    "staging_host": "staging-api.example.test",
    "app_production_host": "app.example.test",
    "app_staging_host": "staging-app.example.test",
    "api_mem_limit": "1536m",
    "app_mem_limit": "512m",
    "acme_email": "ops@example.test",
    "log_group": "/loansight/api",
}
HASH = "$2a$12$" + "a" * 53


def render() -> str:
    """templatefile(): ${name} is a value, $${ is a literal ${."""
    text = TEMPLATE.read_text()
    names = set(re.findall(r"(?<!\$)\$\{(\w+)\}", text))
    assert names == set(VALUES), f"template variables: {sorted(names)}"
    text = re.sub(r"(?<!\$)\$\{(\w+)\}", lambda m: VALUES[m.group(1)], text)
    return text.replace("$${", "${")


def heredoc(text: str, path: str, marker: str) -> str:
    match = re.search(rf"cat > {re.escape(path)} <<'{marker}'\n(.*?)\n{marker}\n", text, re.S)
    assert match, f"no {path} in the template"
    return match.group(1) + "\n"


@pytest.fixture(scope="module")
def rendered() -> str:
    return render()


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_scripts_parse(rendered, tmp_path):
    for name, text in {"cloud-init.sh": rendered, "start.sh": heredoc(rendered, "start.sh", "START")}.items():
        (tmp_path / name).write_text(text)
        subprocess.run(["bash", "-n", str(tmp_path / name)], check=True)


def test_compose_runs_api_and_app_per_environment(rendered):
    compose = yaml.safe_load(heredoc(rendered, "compose.yaml", "COMPOSE"))
    services = compose["services"]
    assert set(services) == {"caddy", "api-production", "api-staging", "app-production", "app-staging"}
    for env in ("production", "staging"):
        app = services[f"app-{env}"]
        assert app["image"].endswith("/loansight-app:${" + env.upper() + "_APP_TAG:-" + env + "}")
        assert app["mem_limit"] == "512m"
        assert services[f"api-{env}"]["mem_limit"] == "1536m"
        assert app["volumes"] == [f"./app/{env}/secrets.toml:/srv/app/.streamlit/secrets.toml:ro"]
        assert "ports" not in app  # only Caddy is reachable from outside
    assert services["caddy"]["env_file"][0]["path"] == "caddy.secrets.env"


def test_caddy_gates_each_app_but_its_health_check(rendered):
    caddy = heredoc(rendered, "Caddyfile", "CADDY")
    for env, host in (("production", "app.example.test"), ("staging", "staging-app.example.test")):
        block = re.search(re.escape(host) + r" \{\n(.*?)\n\}", caddy, re.S).group(1)
        assert "@gated not path /_stcore/health" in block
        default = re.search(r"\{\$" + env.upper() + r"_APP_GATE_HASH:(\S+)\}", block).group(1)
        assert re.fullmatch(r"\$2a\$12\$[./A-Za-z0-9]{53}", default)
        assert f"reverse_proxy app-{env}:8501" in block


@pytest.fixture(scope="module")
def writer(rendered, tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("bin") / "write_app_secrets.py"
    path.write_text(heredoc(rendered, "write_app_secrets.py", "WRITE"))
    return path


def params(*pairs: tuple[str, str]) -> str:
    return json.dumps({"Parameters": [{"Name": n, "Value": v} for n, v in pairs]})


def run(writer: Path, args: list[str], stdin: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(writer), *args], input=stdin, capture_output=True, text=True)


@pytest.fixture
def api_params(tmp_path) -> Path:
    path = tmp_path / "api.json"
    path.write_text(
        params(
            ("/loansight/api/staging/LOANSIGHT_API_KEY", 'k"ey\\1'),
            ("/loansight/api/staging/GROQ_API_KEY", "g"),
        )
    )
    return path


def test_app_secrets_toml(writer, api_params, tmp_path):
    out = tmp_path / "secrets.toml"
    stdin = params(
        ("/loansight/app/staging/GATE_PASSWORD_HASH", HASH),
        ("/loansight/app/staging/auth/client_id", "id"),
        ("/loansight/app/staging/auth/redirect_uri", "https://staging-app.example.test/oauth2callback"),
        ("/loansight/app/staging/auth/google/client_secret", "s'é\n"),
    )
    result = run(writer, ["toml", str(out), "http://api-staging:8000", str(api_params)], stdin)
    assert result.returncode == 0, result.stderr
    secrets = tomllib.loads(out.read_text())
    assert secrets == {
        "api_url": "http://api-staging:8000",
        "api_key": 'k"ey\\1',  # only the app's key, not the LLM keys
        "auth": {
            "client_id": "id",
            "redirect_uri": "https://staging-app.example.test/oauth2callback",
            "google": {"client_secret": "s'é\n"},
        },
    }
    assert "GATE" not in out.read_text()
    assert 'k"ey' not in result.stdout


@pytest.mark.parametrize("name", ["analyst_email", "api_key", "bad-name", "auth/bad-name"])
def test_app_secrets_refuses(writer, api_params, tmp_path, name):
    out = tmp_path / "secrets.toml"
    result = run(
        writer, ["toml", str(out), "u", str(api_params)], params((f"/loansight/app/staging/{name}", "x"))
    )
    assert result.returncode == 1
    assert not out.exists()


def test_app_secrets_need_the_api_key(writer, tmp_path):
    api = tmp_path / "api.json"
    api.write_text(params(("/loansight/api/staging/GROQ_API_KEY", "g")))
    out = tmp_path / "secrets.toml"
    assert run(writer, ["toml", str(out), "u", str(api)], params()).returncode == 3
    assert not out.exists()


def test_caddy_gate_hashes(writer, tmp_path):
    out = tmp_path / "caddy.secrets.env"
    stdin = params(
        ("/loansight/app/staging/GATE_PASSWORD_HASH", HASH + "\n"),
        ("/loansight/app/staging/auth/client_id", "id"),
    )
    assert run(writer, ["caddy", str(out)], stdin).returncode == 0
    assert out.read_text().splitlines()[1:] == [f"STAGING_APP_GATE_HASH='{HASH}'"]


def test_caddy_refuses_a_password_in_place_of_its_hash(writer, tmp_path):
    out = tmp_path / "caddy.secrets.env"
    result = run(
        writer, ["caddy", str(out)], params(("/loansight/app/staging/GATE_PASSWORD_HASH", "hunter2"))
    )
    assert result.returncode == 1
    assert "not a bcrypt hash" in result.stderr
    assert not out.exists()


def test_user_data_fits_in_ec2(rendered):
    """EC2 takes at most 16 KB of user data; infra/api.tf sends the script gzipped."""
    size = len(gzip.compress(rendered.encode(), 9))
    assert size < 16384 * 0.8, f"the gzipped script is {size} bytes, near EC2's 16 KB limit"
