#!/usr/bin/env node
/* Exchange a pairing code for a server-side session.
 *
 *   node scripts/pair.mjs https://gym.example.com ABCD-1234
 *
 * The code comes from the app, signed in as the profile to log into: Settings → Account →
 * "Pair the mobile app". It works once, for five minutes. What comes back is a session like
 * the phone app's: it lasts SESSION_DAYS (90 by default) and "Sign out everywhere" ends it.
 * Pairing again gets a new one but does not end the old: to retire a token, sign out
 * everywhere. By default only the token goes to stdout. With --http the token goes
 * directly into a new mcp/.env and only the independent MCP key goes to stdout. */
import { randomBytes } from 'node:crypto'
import { existsSync, writeFileSync } from 'node:fs'
import { apiBase, apiConfig } from '../src/api-client.js'

const [url, code, mode] = process.argv.slice(2)
const file = new URL('../.env', import.meta.url)
if (mode === '--http' && existsSync(file)) {
  console.error('mcp/.env already exists. To renew the pairing, run without --http and update OPENGYM_TOKEN there.')
  process.exit(2)
}
if (!url || !code || (mode && mode !== '--http')) {
  console.error('usage: node scripts/pair.mjs <openGym URL> <pairing code> [--http]\n  the code: Settings → Account → "Pair the mobile app", in the app signed in as your profile')
  process.exit(2)
}

let base
try { base = apiBase(url) } catch (e) { console.error(e.message); process.exit(2) }

let res
try {
  res = await fetch(base + '/api/pair/redeem', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ code }),
    signal: AbortSignal.timeout(15000),
    // The code is a credential: a redirect would replay it to wherever it points.
    redirect: 'manual',
  })
} catch (e) {
  console.error(`could not reach ${base}: ${e?.cause?.code || e?.name || 'network error'}`)
  process.exit(1)
}
if (res.status >= 300 && res.status < 400) {
  console.error(`${base} redirects (${res.status}): use the https address openGym is actually served at`)
  process.exit(1)
}
const data = await res.json().catch(() => null)
if (!res.ok || !data?.token) {
  console.error(res.status === 400 ? 'that code is wrong or has expired (they last five minutes): make a new one in the app' : `the server answered ${res.status}`)
  process.exit(1)
}
if (mode === '--http') {
  const { token } = apiConfig({ OPENGYM_URL: base, OPENGYM_TOKEN: data.token })
  const key = randomBytes(32).toString('hex')
  writeFileSync(file, `OPENGYM_URL=${base}\nOPENGYM_TOKEN=${token}\nMCP_KEY=${key}\nMCP_ALLOW_WRITES=0\n`, {
    flag: 'wx', mode: 0o600,
  })
  console.error('Created mcp/.env for read-only access. Save this MCP key in your agent’s secret store:')
  console.log(key)
  process.exit(0)
}
console.error(`paired with ${data.user?.name || 'your profile'} (${data.user?.id}). Put this in the MCP config as OPENGYM_TOKEN, with OPENGYM_URL=${base}:`)
console.log(data.token)
