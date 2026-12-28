import { createServer } from 'node:http'
import { timingSafeEqual } from 'node:crypto'
import { StreamableHTTPServerTransport } from '@modelcontextprotocol/sdk/server/streamableHttp.js'
import { apiConfig, apiFetch } from './api-client.js'
import { createToolServer } from './server.js'

export function createHttpServer(env = process.env) {
  const key = env.MCP_KEY || ''
  if (!/^[A-Za-z0-9_-]{32,}$/.test(key) || key === env.OPENGYM_TOKEN) {
    throw new Error('Set a separate MCP_KEY (generate one with openssl rand -hex 32)')
  }
  const expected = Buffer.from(key)
  const api = apiConfig(env)
  // Capture the pairing once. Client headers, cookies and parameters never
  // select the upstream server or the profile, even on a write.
  const options = {
    writes: env.MCP_ALLOW_WRITES === '1',
    writeOptions: { remote: true, env: { OPENGYM_URL: api.base, OPENGYM_TOKEN: api.token } },
    async readState() {
      const { body } = await apiFetch(api, '/api/data')
      if (!body || !Object.hasOwn(body, 'state')) throw new Error('Invalid openGym data response')
      return body.state ?? null
    },
  }

  return createServer(async (req, res) => {
    res.setHeader('Cache-Control', 'no-store')
    if (req.url !== '/mcp') return res.writeHead(404).end()
    // Native clients generally omit Origin. Never derive a trusted origin from Host.
    if (req.headers.origin !== undefined && (!env.MCP_ORIGIN || req.headers.origin !== env.MCP_ORIGIN)) {
      return res.writeHead(403).end()
    }
    const token = Buffer.from(/^Bearer +([\w-]+)$/i.exec(req.headers.authorization || '')?.[1] || '')
    if (token.length !== expected.length || !timingSafeEqual(token, expected)) {
      return res.writeHead(401, { 'WWW-Authenticate': 'Bearer realm="opengym-mcp"' }).end()
    }
    // Stateless JSON responses, no standalone SSE stream or session to delete.
    if (req.method !== 'POST') return res.writeHead(405, { Allow: 'POST' }).end()

    const server = createToolServer(options)
    const transport = new StreamableHTTPServerTransport({
      sessionIdGenerator: undefined, enableJsonResponse: true, maxRequestBodySize: 256 * 1024,
    })
    res.once('close', () => { server.close().catch(() => {}) })
    try {
      await server.connect(transport)
      await transport.handleRequest(req, res)
    } catch {
      if (!res.headersSent) res.writeHead(500)
      res.end()
    }
  })
}
