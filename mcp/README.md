# openGym MCP server

Connect a [Model Context Protocol](https://modelcontextprotocol.io) client to your routines,
workouts, body weight, estimated 1RMs and muscle balance. The tools use the same training
functions as the app. Workout logging is optional.

- For coding agents on your tailnet, use [Streamable HTTP](#streamable-http-over-tailscale).
- For an agent running alongside the data directory, use [local stdio](#local-stdio).

## Streamable HTTP over Tailscale

If Tailscale Serve already points to openGym's web port, use that same HTTPS address.
The optional Compose file adds an authenticated `/mcp` route to nginx. It also works under
`BASE_PATH`, such as `/gym/mcp`. No additional host port is published. The route is reachable
wherever the web app is reachable, so keep the web app private for tailnet-only access.
The machine running the agent must be able to reach that address.

### Enable the endpoint

1. Sign in to the profile you want to share. Open **Settings → Account → Pair the mobile app**.
   Confirm your password in openGym to get a single-use code, valid for five minutes.
2. On the openGym host, run these commands from the repository root with Node 22 or later.
   Substitute the app URL and code. The first command creates a private, git-ignored
   `mcp/.env` and prints the **MCP key**. Store that key in the agent's secret store.

   ```sh
   node mcp/scripts/pair.mjs https://gym.example.ts.net ABCD-1234 --http
   docker compose -f docker-compose.yml -f docker-compose.mcp.yml up -d --build
   ```

3. Configure the client using the fields below. Client configuration file formats vary.

   | Field | Value |
   | --- | --- |
   | Name | `opengym` |
   | Transport | Streamable HTTP |
   | URL | `https://gym.example.ts.net/mcp` |
   | Authorization header | `Bearer <MCP key>` |

   If the client asks for a bearer token, enter the key alone. Ask the agent to list your
   routines. An unauthenticated request should return 401. An authenticated GET returns 405
   because this stateless server answers POST requests directly with JSON. Clients that send
   an Origin header must match the app's `ORIGIN` exactly.

All holders of the key share one paired profile. By default only the nine read tools are
registered. To allow all of those clients to log workouts, change `MCP_ALLOW_WRITES=1` in
`mcp/.env` and recreate the service. Use both Compose files when updating the stack.

```sh
docker compose -f docker-compose.yml -f docker-compose.mcp.yml up -d --force-recreate --no-deps mcp
```

Keep `OPENGYM_TOKEN` on the server. It grants full account access. HTTP tools use it to
retrieve the paired profile directly from the API on each call. The container has no data
mount. **Sign out everywhere** revokes the pairing. To renew an expired pairing, run
`pair.mjs` without `--http` with a new code, replace only `OPENGYM_TOKEN` in `mcp/.env`,
and recreate the service. To revoke agents, replace `MCP_KEY` with the output of
`openssl rand -hex 32` and recreate the service. The MCP key persists across re-pairing
unless you rotate it.

Without Docker, run `npm ci --prefix mcp` then `npm --prefix mcp run start:http` after
pairing. The listener defaults to `127.0.0.1:8787/mcp`. Forward the HTTPS path to that
listener. If needed, set `MCP_ORIGIN` in `mcp/.env` to allow a specific browser origin.

### Agents that only support stdio

On the agent machine, install the dependencies with `npm ci --prefix mcp`. Use the
following launcher with your client's secret injection mechanism. It speaks stdio to
the agent and forwards MCP messages to the same HTTP endpoint over your tailnet.

```json
{
  "mcpServers": {
    "opengym": {
      "command": "node",
      "args": ["/absolute/path/to/openGym/mcp/scripts/remote-stdio.mjs"],
      "env": {
        "MCP_URL": "https://gym.example.ts.net/mcp",
        "MCP_KEY": "<MCP key>"
      }
    }
  }
}
```

## Local stdio

The client can launch the MCP server directly on the machine holding openGym's data.
Reads use the files on disk. Workout logging needs [pairing](#pairing).

### 1. Install

```bash
cd mcp
npm ci
```

### 2. Point it at your data

The MCP server reads the same `./data` directory `docker compose up` creates. Pick the profile
to answer for — its user id is in `./data/db.json` under `users[].id`:

```bash
# single-user instance (the common self-hosted case) — auto-detected:
node src/index.js

# multi-user instance, or just to be explicit:
OPENGYM_UID=<your-uid> OPENGYM_DATA=/path/to/openGym/data node src/index.js
```

### 3. Register with your LLM client

Add the server to your LLM client's MCP config. For Claude Desktop, edit
`claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`):

```jsonc
{
  "mcpServers": {
    "opengym": {
      "command": "node",
      "args": ["/absolute/path/to/openGym/mcp/src/index.js"],
      "env": {
        "OPENGYM_DATA": "/absolute/path/to/openGym/data",
        "OPENGYM_UID": "<your-uid>"   // optional — auto-detected if you have one profile
      }
    }
  }
}
```

For Cursor and other MCP-compatible clients, see the client's MCP docs — the same `command` +
`args` + `env` shape is what every stdio MCP server expects.

Restart the client; you should see the openGym tools appear with "serving profile \<name\>" on
the server's stderr.

## Tools

Nine read-only tools, and one that writes:

| Tool | What it answers |
|---|---|
| `list_routines` | What routines are saved in my profile? (names + exercise counts) |
| `get_routine` | What does the Push Day routine prescribe? (sets/reps/weight and rest per exercise) |
| `preview_session` | What will the app actually put on screen when I start this routine — after the progression policy and my history have overridden the plan? |
| `get_week_plan` | What's planned when: the next seven days with their routines and how each was decided (coach week, a pinned session, an override, the weekday plan), the current coach week when one is running, and the weekday table. |
| `list_workouts` | Recent sessions — newest first, with dates, sets done/planned, volume, duration, PRs. |
| `get_workout` | Full set-by-set breakdown of one session, by `workout_id` or by date. On a day with two sessions the date alone returns both ids to pick from rather than guessing at one. |
| `get_bodyweight` | Weigh-ins with the latest weight, the goal line, and deltas vs goal. |
| `estimate_1rm` | All-time best 1RM for an exercise + the trend, or a PR table across all exercises. |
| `muscle_balance` | Which muscles I've trained this week/month/all-time, ranked + which I've neglected. |
| `log_workout` | *Writes.* "I did dumbbell curls, 12 kg, 12/12/10" → a logged session in your history, on every device. Needs pairing: [Logging workouts](#logging-workouts). |

`get_routine` and `preview_session` answer two different questions, and confusing them is the
easiest way for a coach to give wrong advice. `get_routine` reports what the routine *stores*.
`preview_session` reports what the athlete will actually *see*: a routine holding "squat 3×8 @
60 kg" opens at 75 kg if the policy progressed or deloaded from that routine's last logged
session. The routine's own weight is the last fallback the session builder consults, not the
first; its reps hold unless a policy that moves reps moved them, or the profile starts planned
sessions from the last session (`starts_from`). Ask `preview_session` before naming a weight.

Each tool returns JSON the LLM can format as it likes; structured fields (sets, dates, levels)
are pre-formatted into human-readable labels in `src/labels.js` so the LLM doesn't need to
re-interpret them.

## Logging workouts

`log_workout` lets you tell your LLM what you did instead of tapping it in:

> "Log today: dumbbell curls, 12 kg, three sets of 12 except the last was 10. Then planks, 3 × 60 s."

The LLM turns that into exercises and sets; the tool matches the exercises against your library,
builds the workout the way the app's Finish button does (PR badges, the next suggested weight,
warm-ups kept out of volume) and saves it through your openGym server, so every signed-in
device shows it within half a minute. Asking for the same thing twice logs it once.

Exercise names are matched the way a CSV import matches them. A common name resolves to the
library's default variant ("shoulder press" is the barbell one, "leg press" the 45° sled), and the
reply shows what it was matched to so the LLM can check with you. What it will not do is pick
between two entries: "lever chest press" is two in the library, and a name like that, or one that
matches nothing, comes back as a question with candidates. It only creates one of your own
exercises when you confirm the library has none.

It saves at most 20 workouts an hour (a forgotten week is fine, a client stuck in a loop is
not), and each save leaves one line on the MCP server's stderr with the workout's id, day and
the server revision it landed at. Workouts it logged have ids starting with `mw`.

### Pairing

These steps apply to local stdio. For HTTP use the [server setup](#enable-the-endpoint).

Writes go through the api rather than straight into `./data`, because the api is what keeps a
phone's sync and this write from overwriting each other. So the MCP server needs your server's
address and a sign-in:

1. In the app, signed in as the profile to log into: **Settings → Account → Pair the mobile app**.
   It shows a one-time code (valid five minutes).
2. Turn the code into a token:

   ```bash
   node mcp/scripts/pair.mjs https://gym.example.com ABCD-1234
   ```

3. Add both to the MCP server's `env` in your client config:

   ```jsonc
   "env": {
     "OPENGYM_DATA": "/absolute/path/to/openGym/data",
     "OPENGYM_URL": "https://gym.example.com",
     "OPENGYM_TOKEN": "<the token pair.mjs printed>"
   }
   ```

Things to know about that token:

- It is a **full sign-in to your profile**, the same kind the paired phone app holds, not a
  workout-only key. Your client's config file holds it in plain text; treat it like a password.
- `OPENGYM_URL` has to be `https://` (plain `http://` only to `localhost`), so it never crosses a
  network in the clear.
- It lasts `SESSION_DAYS` (90 days by default). **Sign out everywhere** in Settings ends it at
  once. Either way `log_workout` then says the token was not accepted: pair again.
- Pairing again gets you a new token but does **not** end the old one. To retire a token you
  think has leaked, use Sign out everywhere (which also disconnects paired phones).
- If the MCP server also reads a `./data` directory, the token has to belong to the same profile
  (`OPENGYM_UID`); a token for another one is refused. The server can be remote: without
  `OPENGYM_DATA` the read tools have nothing to read, but `log_workout` still works.

### What it does not do (yet)

- Cardio by time and speed, supersets, per-side sets. Log those in the app.
- Edit or delete a workout. Fix a mistake in the app's History.
- Complete a routine's session. A logged workout is freestyle: it counts in history, stats,
  1RM, PRs and the muscle map, and like any freestyle session it can inform a routine that has
  no history of its own, but it does not tick off a planned day or a coach week's session.

## How it reuses the training logic

The MCP server imports the training helpers under `frontend/src/lib/` directly as Node ESM
and calls the same functions the React UI does (`history.js`, `onerm.js`, `muscles.js`,
`exercises.js`). The numbers it returns match what the Stats screen shows, because they are
the same code.

The one lib file that wasn't Node-safe was `i18n.js` (Vite's `import.meta.glob` at module
top level) — split into `i18n-core.js` (pure, Node-safe) + `i18n.js` (Vite/React bits,
re-exports from core). `exercises.js` got a one-line `import.meta.env || {}` guard. No new
dependencies landed in `frontend/`, no public exports changed.

## Tests

Run `npm ci --prefix api` and `npm ci --prefix mcp`, then `npm --prefix mcp test` and
`npm --prefix mcp run check:node-loadable`. The suite exercises the official SDK client,
authentication, the stdio bridge, read-only access and workout logging through a temporary
openGym API. The real API tests require the API dependencies.

## License

AGPL-3.0-or-later, same as openGym.
