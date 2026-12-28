import { afterEach, describe, expect, test } from 'vitest'
import { createServer } from 'node:http'
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { once } from 'node:events'
import { fileURLToPath } from 'node:url'
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js'
import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js'
import { createHttpServer } from '../src/http.js'
import { _seedStateForTests } from '../src/state.js'
import { TOOLS } from '../src/tools.js'

const key = '0123456789abcdef'.repeat(4)
const origin = 'https://gym.example.com'
const env = { MCP_KEY: key, MCP_ORIGIN: origin, OPENGYM_URL: 'http://localhost', OPENGYM_TOKEN: 'paired.session' }
const headers = { authorization: 'Bearer ' + key }
const servers = [], clients = []
async function listen(server) {
  servers.push(server)
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  return 'http://127.0.0.1:' + server.address().port
}
afterEach(async () => {
  for (const client of clients.splice(0)) await client.close()
  for (const server of servers.splice(0)) server.close()
})

async function connect(config) {
  const url = new URL('/mcp', await listen(createHttpServer(config)))
  const client = new Client({ name: 'generic-client', version: '1' })
  clients.push(client)
  await client.connect(new StreamableHTTPClientTransport(url, { requestInit: { headers: { ...headers, origin } } }))
  return client
}

describe('Streamable HTTP', () => {
  test('pair --http prints only the MCP key and protects the server credential', async () => {
    const api = await listen(createServer((req, res) => {
      res.end(JSON.stringify({ token: env.OPENGYM_TOKEN }))
    }))
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gym-http-pair-'))
    try {
      for (const name of ['scripts/pair.mjs', 'src/api-client.js', 'package.json']) {
        const target = path.join(dir, name)
        fs.mkdirSync(path.dirname(target), { recursive: true })
        fs.copyFileSync(new URL('../' + name, import.meta.url), target)
      }
      const pair = () => promisify(execFile)(process.execPath, ['scripts/pair.mjs', api, 'test-code', '--http'], { cwd: dir })
      const { stdout, stderr } = await pair()
      expect(stdout.trim()).toMatch(/^[a-f0-9]{64}$/)
      expect(stderr).not.toContain(env.OPENGYM_TOKEN)
      const file = path.join(dir, '.env')
      if (process.platform !== 'win32') expect(fs.statSync(file).mode & 0o777).toBe(0o600)
      const config = fs.readFileSync(file, 'utf8')
      expect(config).toContain('MCP_KEY=' + stdout.trim())
      expect(config).toContain('OPENGYM_TOKEN=' + env.OPENGYM_TOKEN)
      expect(config).toContain('MCP_ALLOW_WRITES=0')
      await expect(pair()).rejects.toThrow(/already exists/)
      expect(fs.readFileSync(file, 'utf8')).toBe(config)
    } finally {
      fs.rmSync(dir, { recursive: true, force: true })
    }
  })

  test('requires an independent MCP credential and a configured pairing', () => {
    for (const MCP_KEY of ['', 'short', 'x '.repeat(32)]) {
      expect(() => createHttpServer({ ...env, MCP_KEY })).toThrow(/MCP_KEY/)
    }
    expect(() => createHttpServer({ ...env, OPENGYM_TOKEN: key })).toThrow(/MCP_KEY/)
    expect(() => createHttpServer({ ...env, OPENGYM_TOKEN: '' })).toThrow(/OPENGYM_TOKEN/)
  })

  test('authenticates every request, rejects other origins, and has no public SSE stream', async () => {
    const url = await listen(createHttpServer(env)) + '/mcp'
    for (const authorization of ['', 'Bearer ' + 'z'.repeat(64), 'Bearer paired.session']) {
      const response = await fetch(url, { method: 'POST', headers: { authorization, cookie: 'gymsid=paired.session' } })
      expect(response.status).toBe(401)
      expect(response.headers.get('www-authenticate')).toMatch(/^Bearer/)
    }
    expect((await fetch(url, { headers: { ...headers, origin: 'https://other.example' } })).status).toBe(403)
    expect((await fetch(url + '/other', { headers })).status).toBe(404)
    for (const method of ['GET', 'DELETE']) {
      const res = await fetch(url, { headers, method })
      expect(res.status).toBe(405)
      expect(res.headers.get('allow')).toBe('POST')
    }
  })

  test('an agent with only stdio can use the same remote endpoint', async () => {
    const api = await listen(createServer((req, res) => {
      res.end(JSON.stringify({ state: { routines: [{ name: 'Bridged', ex: [] }] } }))
    }))
    const url = await listen(createHttpServer({ ...env, OPENGYM_URL: api })) + '/mcp'
    const client = new Client({ name: 'stdio-test', version: '1' })
    clients.push(client)
    await client.connect(new StdioClientTransport({
      command: process.execPath,
      args: [fileURLToPath(new URL('../scripts/remote-stdio.mjs', import.meta.url))],
      env: { MCP_URL: url, MCP_KEY: key },
    }))
    const result = await client.callTool({ name: 'list_routines', arguments: {} })
    expect(result.content[0].text).toContain('Bridged')
  })

  test('the SDK lists only read tools by default and reads a fresh paired snapshot each time', async () => {
    _seedStateForTests({ routines: [{ name: 'Unrelated local state' }] })
    let state = { routines: [{ name: 'Remote day', id: 'r1', ex: [] }] }
    const calls = []
    const api = await listen(createServer((req, res) => {
      calls.push([req.method, req.url, req.headers.authorization])
      if (state === undefined) return res.writeHead(401).end()
      res.end(JSON.stringify({ state }))
    }))
    const client = await connect({ ...env, OPENGYM_URL: api })
    const { tools } = await client.listTools()
    expect(tools.map(t => t.name)).toEqual(TOOLS.map(t => t.name))
    expect(tools.every(t => t.annotations.readOnlyHint)).toBe(true)
    const read = () => client.callTool({ name: 'list_routines', arguments: {} })
    expect(JSON.parse((await read()).content[0].text).routines[0].name).toBe('Remote day')
    state = null
    expect((await read()).content[0].text).toContain('no synced state')
    state = undefined
    const expired = await read()
    expect(expired.isError).toBe(true)
    expect(expired.content[0].text).toContain('EAUTH')
    expect(expired.content[0].text).not.toContain(env.OPENGYM_TOKEN)
    expect((await client.callTool({ name: 'log_workout', arguments: {} })).isError).toBe(true)
    expect(calls).toEqual(Array(3).fill(['GET', '/api/data', 'Bearer paired.session']))
  })
})
