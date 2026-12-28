# Deploy openGym from your Mac

Push code to the app repository. When you want to deploy, select a published main commit
from your Mac. The server pulls the images and runs Docker Compose locally. Your Mac can
go offline after GitHub accepts the request.

| Event | Where it runs | Result |
| --- | --- | --- |
| Branch push or pull request | GitHub-hosted runners | Dependency checks, relevant test suites and image checks |
| App or deployment changes on main | GitHub-hosted runners | After tests and a deployment rehearsal, publish API, web and MCP for amd64 and arm64 to GHCR |
| Manual deployment | Private Linux runner | Verify successful main publication, pull the selected SHA, check revision labels and pin digests |
| Failed health check | Same runner | Restart the last healthy images and report a failed job |
| Manual rollback | Same runner | Switch back to the previous healthy image set |

Documentation-only commits can skip publication. Use a SHA with a successful **deployable**
job in the [Tests workflow](https://github.com/oransim/opengym-oran/actions/workflows/test.yml).
Deployments use a short maintenance window for a consistent data backup and container restart.

## Rehearse locally

From the app repository root, with Python 3.9+, Bash, Docker and Docker Compose v2 or later:

```sh
python3 -B -m unittest discover -s deploy
python3 -B deploy/rehearse.py
python3 -B deploy/rehearse.py --without-mcp
```

The rehearsal builds from the working tree, runs a registry on the Docker engine's loopback,
publishes three fixture revisions, removes their tags locally and pulls them through the real
deployment code. It uses a random Compose project, localhost port and temporary directory.
It registers a test user, optionally pairs MCP, verifies the backup, deliberately breaks the web
image and checks account access after automatic recovery and manual rollback. It removes its
containers and test tags on exit. GitHub's workflow status response is simulated. No GitHub
credentials, production files or Tailscale access are needed for the rehearsal.

## One-time setup when the server is ready

### 1. Separate the private runner from public CI

The app repository is public. Follow [GitHub's self-hosted runner security guidance](https://docs.github.com/en/actions/reference/security/secure-use#hardening-for-self-hosted-runners).
Keep hosted CI in `oransim/opengym-oran`. Create a **private** repository called
`oransim/opengym-deploy` with a `main` branch. Copy only [production.yml](production.yml)
to `.github/workflows/production.yml` on that branch. Keep repository access limited to
trusted server operators. Anyone who can run arbitrary jobs there could control Docker.

Protect main in each repository. Require `tests-ok` in the app repository. Where supported,
restrict the private repository's `production` environment to main and add a reviewer if desired.
The deployment workflow has no checkout step. It invokes the host's installed script and
accepts only a 40-character commit SHA or `rollback`.

### 2. Prepare the server

Use a dedicated non-root Linux account on the server with Python 3.9+, Docker Engine and
Docker Compose v2.20+ available to that account. Keep the GitHub runner's working directory
separate from the deployment directory. The runner needs [outbound HTTPS to GitHub](https://docs.github.com/en/actions/reference/runners/self-hosted-runners#communication)
and access to GHCR. For private GHCR packages, authenticate Docker as the runner account with
read access to the app packages. Keep registry credentials on the host.

From a reviewed copy of this app repository, as the runner account, run:

```sh
sudo install -d -m 700 -o "$(id -un)" -g "$(id -gn)" /opt/opengym
./deploy/install.sh
```

This installs the runner script and Compose files and creates a private `/opt/opengym/.env`.
The installer refuses an existing installation. Set `ORIGIN` to your Tailscale HTTPS origin
and keep `WEB_PORT=127.0.0.1:8080`. Configure recovery mail as described in
[Self-hosting](../docs/SELF_HOSTING.md). A new installation starts with empty data.
To migrate an existing installation, stop writes and securely copy its backed-up `data/`
and settings into the installation before the first deployment. Only one API may write
that directory. Keep the runner files, backups, settings and credentials outside source control.

In the **private** repository, [register a self-hosted Linux runner](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/add-runners).
Keep the default labels, add `opengym-production` and install it as a service under the
account above. Check that it shows as idle. No runner registration token goes in the app.

Use [Tailscale Serve](https://tailscale.com/kb/1312/serve) to forward the tailnet HTTPS
address to `http://127.0.0.1:8080`. Keep an existing mapping if it already serves that port.
Restrict access to your devices until you register the first admin. The runner does not
require incoming SSH or a public webhook.

### 3. Request a release

With the GitHub CLI authenticated on your Mac, wait for the main push to finish, then run
one of the following commands in the app checkout:

```sh
# Deploy the currently checked out commit if it passed publication on main
./deploy/request.sh

# Or fetch and request the main tip once its publication is green
git fetch origin main
./deploy/request.sh "$(git rev-parse FETCH_HEAD)"

# Roll back to the previous healthy deployment
./deploy/request.sh rollback
```

Set `OPENGYM_DEPLOY_REPO=owner/private-repo` if you chose a different controller repository.
The command confirms dispatch and prints the link to check completion. You can also use
**Actions → Deploy openGym → Run workflow** on main in the private repository. After the
first deployment, open the app through Tailscale and check `/api/health` for `ok` and
`writable`. The runner checks the app and API on loopback, independently of Tailscale.

### Optional MCP

After signing in, create the pairing file using the [HTTP pairing instructions](../mcp/README.md#enable-the-endpoint).
Transfer the resulting `mcp/.env` securely to `/opt/opengym/mcp/.env` readable only by the
runner account. Use the deployment command in place of starting a second stack. Request
the same published SHA again to add MCP. Keep the pairing file available for rollback.
The runner checks for a 401 on anonymous requests. An agent can verify pairing with
`list_routines`. Pairing renewal or other settings changes take effect on container recreation.

## Operations and recovery

- The project is `opengym-prod`. Inspect it with `docker ps --filter label=com.docker.compose.project=opengym-prod`.
  Check `/opt/opengym/releases.json` for current and previous digests. Repeating an identical
  release checks health without restarting it. Concurrency and a local lock prevent overlapping deployments.
- Each rollout saves a compressed snapshot of `data/` under `/opt/opengym/backups/` before
  starting new images. The seven newest snapshots are kept after successful deployments.
  Copy backups off-host and protect them like credentials. Back up configuration separately.
- Rollback changes images and preserves live data. Review data format compatibility before
  upgrading. Restoring an archive is a separate maintenance operation that can discard recent
  writes. Stop the stack, preserve the existing data and restore into a fresh directory.
- An interrupted upgrade leaves `pending.json`. The next request first restores the last
  committed release and reports failure so you can inspect and retry. For an interrupted
  first install there is no fallback. Inspect the project, stop the incomplete stack and
  preserve data before moving the pending file aside.
- Runner code and Compose templates stay on the host. Review and copy changes to those files
  separately when deployment infrastructure changes. Application deployments never execute
  a script from the selected public commit.
