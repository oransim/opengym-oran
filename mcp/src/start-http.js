import { createHttpServer } from './http.js'

const host = process.env.MCP_BIND || '127.0.0.1'
const port = Number(process.env.MCP_PORT || 8787)
createHttpServer().listen(port, host, () => {
  console.error(`[opengym-mcp] listening on ${host}:${port}/mcp (${process.env.MCP_ALLOW_WRITES === '1' ? 'workout logging enabled' : 'read only'})`)
})
