#!/usr/bin/env python3
"""Installed on the production host. Takes a tested SHA or 'rollback', never runs checkout code."""
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

REPO = "oransim/opengym-oran"
REGISTRY = "ghcr.io/oransim/opengym-oran"
REVISION = "org.opencontainers.image.revision"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def github(endpoint):
    url = f"https://api.github.com/repos/{REPO}/actions/{endpoint}"
    with urllib.request.urlopen(url, timeout=20) as response:
        return json.load(response)


def check_ci(sha, fetch=github):
    runs = fetch(f"workflows/test.yml/runs?branch=main&event=push&status=success&head_sha={sha}")
    for run in runs["workflow_runs"]:
        if (run["head_sha"] == sha and run["head_branch"] == "main" and run["event"] == "push"
                and run["conclusion"] == "success" and run["status"] == "completed"
                and run["head_repository"]["full_name"] == REPO):
            # A successful docs-only workflow can have skipped publication.
            jobs = fetch(f"runs/{int(run['id'])}/jobs?per_page=100")["jobs"]
            if any(j["name"] == "deployable" and j["conclusion"] == "success" for j in jobs):
                return
    raise RuntimeError("No successful main push with a complete published image set for this SHA")


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def write_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=2) + "\n")
    tmp.replace(path)


class Deployment:
    def __init__(self, home, project="opengym-prod", registry=REGISTRY, timeout=90):
        self.home = home.resolve()
        self.project = project
        self.registry = registry
        self.timeout = timeout
        self.state = self.home / "releases.json"
        self.pending = self.home / "pending.json"
        self.override = self.home / "images.json"
        self.base = ["docker", "compose", "--project-directory", str(self.home), "-p", project,
                        "--env-file", str(self.home / ".env"), "-f", str(self.home / "docker-compose.yml")]

    @property
    def services(self):
        return ["api", "web"] + (["mcp"] if (self.home / "mcp/.env").is_file() else [])

    def resolve(self, sha):
        images = {}
        for service in self.services:
            repo = f"{self.registry}-{service}"
            tag = f"{repo}:sha-{sha}"
            subprocess.run(["docker", "pull", "--quiet", tag], check=True)
            info = json.loads(output("docker", "image", "inspect", tag))[0]
            require((info["Config"].get("Labels") or {}).get(REVISION) == sha,
                    f"{service}: unexpected source revision")
            # Fail closed if more than one digest could match the tag.
            matches = [v for v in info["RepoDigests"] if v.startswith(repo + "@sha256:")]
            require(len(matches) == 1, f"{service}: ambiguous registry digest")
            images[service] = matches[0]
        return {"sha": sha, "images": images}

    def configure(self, release):
        images = release["images"]
        require(set(images) in ({"api", "web"}, {"api", "web", "mcp"}), "Unexpected services")
        self.mcp = "mcp" in images
        self.compose = self.base.copy()
        if self.mcp:
            self.compose += ["-f", str(self.home / "docker-compose.mcp.yml")]
        self.compose += ["-f", str(self.override)]
        for service, ref in images.items():
            pattern = re.escape(self.registry + "-" + service) + r"@sha256:[0-9a-f]{64}"
            require(re.fullmatch(pattern, ref), "Unexpected image reference")
        refs = {**images, "data-permissions": images["api"]}
        write_json(self.override, {"services": {k: {"image": v} for k, v in refs.items()}})
        # Contains resolved server secrets. Never print or persist this output.
        config = json.loads(output(*self.compose, "config", "--format", "json"))["services"]
        port, = config["web"]["ports"]
        require(port.get("host_ip") == "127.0.0.1" and str(port["published"]).isdigit(),
                "Set WEB_PORT=127.0.0.1:<fixed port> and use Tailscale Serve")
        prefix = config["web"]["environment"].get("BASE_PATH", "")
        self.url = f"http://127.0.0.1:{port['published']}{prefix}"
        require(all(config[k]["image"] == v for k, v in refs.items()), "Compose image mismatch")

    def backup(self, image):
        folder = self.home / "backups"
        folder.mkdir(mode=0o700, exist_ok=True)
        archive = folder / f"data-{time.time_ns()}.tar.gz"
        # The host runner need not be able to read files owned by container UID 10001.
        with archive.with_suffix(".partial").open("xb") as stream:
            subprocess.run(["docker", "run", "--rm", "--network", "none", "--read-only",
                            "--user", "0:0", "--mount", f"type=bind,src={self.home}/data,dst=/data,readonly",
                            "--entrypoint", "tar", image, "-C", "/data", "-czf", "-", "."],
                           stdout=stream, check=True)
        archive.with_suffix(".partial").replace(archive)
        print("Saved", archive.name, flush=True)

    def health(self):
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                with urllib.request.urlopen(self.url + "/api/health", timeout=3) as response:
                    health = json.load(response)
                with urllib.request.urlopen(self.url + "/", timeout=3) as response:
                    web = b'id="root"' in response.read()
                if self.mcp:
                    try:
                        with urllib.request.urlopen(self.url + "/mcp", timeout=3):
                            raise RuntimeError("MCP accepted an anonymous request")
                    except urllib.error.HTTPError as err:
                        if err.code != 401:
                            raise
                if health.get("ok") and health.get("writable") and web:
                    return
            except (OSError, ValueError):
                pass
            if time.monotonic() >= deadline:
                raise RuntimeError("Web, writable API or MCP readiness check failed")
            time.sleep(1)

    def start(self, release):
        self.configure(release)
        subprocess.run([*self.compose, "up", "-d", "--no-build", "--pull", "never",
                        "--force-recreate", "--remove-orphans"], check=True)
        self.health()
        print("Healthy:", release["sha"], flush=True)

    def run(self, target, verify=check_ci):
        require(target == "rollback" or re.fullmatch("[0-9a-f]{40}", target), "Expected full SHA or rollback")
        with (self.home / "deploy.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            history = json.loads(self.state.read_text()) if self.state.exists() else {}
            current = history.get("current")
            if self.pending.exists():
                # A hard interruption might have happened on either side of the state commit.
                require(current, "Interrupted first install. Inspect pending.json and the stack before retrying.")
                self.start(current)
                self.pending.unlink()
                raise RuntimeError("Recovered the last committed release after interruption. Re-run the request.")
            if target == "rollback":
                candidate = history.get("previous")
                require(candidate, "No previous healthy release")
            else:
                verify(target)
                candidate = self.resolve(target)
            if candidate == current:
                self.configure(current)
                self.health()
                print("Already healthy:", target)
                return
            if current:
                # Rollback must be possible before any downtime.
                self.configure(current)
                for ref in set(current["images"].values()) | set(candidate["images"].values()):
                    exists = subprocess.run(["docker", "image", "inspect", ref],
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    if exists.returncode:
                        subprocess.run(["docker", "pull", "--quiet", ref], check=True)
            else:
                existing = output("docker", "ps", "-aq", "--filter", f"label=com.docker.compose.project={self.project}")
                require(not existing, "Unmanaged Compose project already exists")
            self.configure(candidate)
            if current:
                self.configure(current)
            data = self.home / "data"
            data.mkdir(exist_ok=True)
            write_json(self.pending, candidate)
            try:
                if current:
                    subprocess.run([*self.compose, "stop", *current["images"]], check=True)
                self.backup((current or candidate)["images"]["api"])
                self.start(candidate)
                write_json(self.state, {"current": candidate, "previous": current})
            except BaseException:
                if current:
                    print("Restoring previous release", flush=True)
                    self.start(current)
                else:
                    subprocess.run([*self.compose, "down"], check=True)
                self.pending.unlink()
                raise
            self.pending.unlink()
            # Keep a bounded set of successful snapshots. Never restore data automatically.
            for old in sorted((self.home / "backups").glob("data-[0-9]*.tar.gz"))[:-7]:
                old.unlink()


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        require(len(sys.argv) == 2, "Usage: runner.py <full-sha|rollback>")
        Deployment(Path(__file__).parent).run(sys.argv[1])
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"Deployment failed: {error}")
