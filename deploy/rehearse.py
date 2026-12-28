#!/usr/bin/env python3
"""Run the production deployment path with a local registry and disposable data."""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tarfile
import tempfile
import time
import urllib.request

from runner import Deployment, REVISION, REPO, check_ci, output, require

ROOT = Path(__file__).resolve().parents[1]
REGISTRY_IMAGE = "registry@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373"
CI_IMAGES = {"api": "opengym-api:published", "web": "opengym-web:ci", "mcp": "opengym-mcp:ci"}


def docker(*args, recipe=None):
    subprocess.run(["docker", *args], check=True, input=recipe, text=True)


def check_fixture(sha):
    # GitHub is the only simulated service. Exercise the real success/skip checks.
    def fetch(path):
        if path.startswith("workflows/"):
            return {"workflow_runs": [{"id": 7, "head_repository": {"full_name": REPO},
                    "head_sha": sha, "head_branch": "main", "event": "push",
                    "status": "completed", "conclusion": "success"}]}
        return {"jobs": [{"name": "deployable", "conclusion": "skipped" if sha == "0"*40 else "success"}]}
    check_ci(sha, fetch)


def exercise(app, bases, tags):
    def publish(sha, broken=False):
        for service, base in bases.items():
            tag = f"{app.registry}-{service}:sha-{sha}"
            tags.append(tag)
            recipe = f"FROM {base}\nLABEL {REVISION}={sha}\n"
            if broken and service == "web":
                recipe += 'USER root\nRUN echo broken > /usr/share/nginx/html/index.html\nUSER 101\n'
            docker("build", "--provenance=false", "-q", "-t", tag, "-", recipe=recipe)
            docker("push", "--quiet", tag)
            docker("image", "rm", tag)

    password = "rehearsal-only-strong-password"
    cookie = None

    def post(path, body, headers=None):
        req = urllib.request.Request(app.url + path, data=json.dumps(body).encode(),
                                     headers={"Origin": app.url, "Content-Type": "application/json", **(headers or {})})
        with urllib.request.urlopen(req, timeout=10) as res:
            return json.load(res), res.headers

    def account(action):
        nonlocal cookie
        data, headers = post("/api/" + action + "/password", {
            "name": "Rehearsal", "email": "rehearsal@example.com", "password": password})
        cookie = headers["Set-Cookie"].split(";")[0]
        return data["user"]["id"]

    def check_mcp():
        result, _ = post("/mcp", {"jsonrpc": "2.0", "id": 42, "method": "tools/call",
                                  "params": {"name": "list_routines", "arguments": {}}},
                         {"Authorization": "Bearer " + key, "Accept": "application/json, text/event-stream"})
        require(not result["result"].get("isError"), "Paired MCP read failed")

    def refused(target, expected):
        try:
            app.run(target, check_fixture)
        except RuntimeError as error:
            require(expected in str(error), str(error))
        else:
            raise RuntimeError(f"Accepted invalid release: {target}")

    first, second, broken = ("1"*40, "2"*40, "3"*40)
    refused("edge", "Expected full SHA")
    refused("0"*40, "No successful main")
    refused("rollback", "No previous")
    print("Publishing initial release", flush=True)
    publish(first)
    app.run(first, check_fixture)
    user = account("register")
    app.run(first, check_fixture)
    if "mcp" in bases:
        pair, _ = post("/api/pair/create", {"current": password}, {"Cookie": cookie})
        session, _ = post("/api/pair/redeem", {"code": pair["code"]})
        key = secrets.token_hex(32)
        (app.home / "mcp").mkdir()
        (app.home / "mcp/.env").write_text(f"MCP_KEY={key}\nOPENGYM_TOKEN={session['token']}\n")
    print("Upgrading with a persisted account", flush=True)
    publish(second)
    app.run(second, check_fixture)
    require(account("login") == user, "Account lost on upgrade")
    if "mcp" in bases:
        check_mcp()
    snapshot = sorted((app.home / "backups").glob("*.tar.gz"))[-1]
    with tarfile.open(snapshot) as archive:
        require(user in archive.extractfile("./db.json").read().decode(), "Account missing in backup")
    print("Forcing a bad web rollout", flush=True)
    publish(broken, broken=True)
    refused(broken, "readiness check failed")
    require(json.loads(app.state.read_text())["current"]["sha"] == second, "Bad release committed")
    require(account("login") == user, "Automatic recovery failed")
    if "mcp" in bases:
        check_mcp()
    print("Requesting manual rollback", flush=True)
    app.run("rollback")
    require(json.loads(app.state.read_text())["current"]["sha"] == first, "Rollback failed")
    require(account("login") == user, "Account lost on rollback")
    for service in ["api", "web"]:
        cid = output(*app.compose, "ps", "-q", service)
        label = output("docker", "inspect", "-f", '{{index .Config.Labels "' + REVISION + '"}}', cid)
        require(label == first, "Unexpected running revision for " + service)
    print("PASS: registry, CI gate, install, authentication, idempotence, backup, upgrade, recovery and rollback")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--built", action="store_true", help="Use the image tags built in the CI job")
    parser.add_argument("--without-mcp", action="store_true")
    args = parser.parse_args()
    # The default builder for this context can see the loaded local images.
    os.environ["BUILDX_BUILDER"] = output("docker", "context", "show")
    project = "ogtest-" + secrets.token_hex(5)
    tags = []
    with tempfile.TemporaryDirectory(prefix="ogtest-") as tmp:
        home = Path(tmp).resolve()
        for name in ["docker-compose.yml", "docker-compose.mcp.yml"]:
            shutil.copy(ROOT / name, home)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        (home / ".env").write_text(f"WEB_PORT=127.0.0.1:{port}\nORIGIN=http://127.0.0.1:{port}\n")
        # Docker Desktop resolves a push from the daemon's Linux VM. Listen on
        # that loopback, never on a LAN interface or a forwarded Mac port.
        address = f"127.0.0.1:{50000 + secrets.randbelow(10000)}"
        registry = output("docker", "run", "-d", "--rm", "--network", "host",
                          "-e", "REGISTRY_HTTP_ADDR=" + address, REGISTRY_IMAGE)
        bases = {}
        app = None
        try:
            for _ in range(30):
                if "listening on " + address in subprocess.check_output(
                        ["docker", "logs", registry], stderr=subprocess.STDOUT, text=True):
                    break
                time.sleep(0.25)
            else:
                raise RuntimeError("Local registry unavailable")
            app = Deployment(home, project, address + "/opengym", timeout=12)
            for service in (["api", "web"] if args.without_mcp else CI_IMAGES):
                if args.built:
                    bases[service] = CI_IMAGES[service]
                else:
                    base = f"{project}-{service}:base"
                    tags.append(base)
                    docker("build", "-q", "--provenance=false", "-t", base, "-f", str(ROOT/service/"Dockerfile"),
                           str(ROOT/"api" if service == "api" else ROOT))
                    bases[service] = base
            exercise(app, bases, tags)
        finally:
            if app and app.override.exists():
                subprocess.run([*app.compose, "down", "--remove-orphans"], check=True)
            if (home / "data").exists() and os.getuid() != 0:
                docker("run", "--rm", "--user", "0:0", "--network", "none",
                       "-v", str(home / "data") + ":/data", bases["api"],
                       "chown", "-R", f"{os.getuid()}:{os.getgid()}", "/data")
            docker("stop", registry)
            if tags:
                subprocess.run(["docker", "image", "rm", *tags], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
