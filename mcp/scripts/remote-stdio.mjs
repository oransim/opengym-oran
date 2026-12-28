#!/usr/bin/env node
// For agents that only launch stdio servers. The SDK handles framing on both
// ends. No local data, tool definitions or openGym account token are needed.
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js'
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js'
import { apiBase } from '../src/api-client.js'

const { MCP_URL, MCP_KEY } = process.env
if (!MCP_URL || !MCP_KEY) throw new Error('Set MCP_URL (including /mcp) and MCP_KEY')
const remote = new StreamableHTTPClientTransport(new URL(apiBase(MCP_URL)), {
  requestInit: { headers: { authorization: 'Bearer ' + MCP_KEY } },
})
const local = new StdioServerTransport()
remote.onmessage = message => {
  if (message.result?.protocolVersion) remote.setProtocolVersion(message.result.protocolVersion)
  local.send(message).catch(() => remote.close())
}
local.onmessage = message => {
  remote.send(message).catch(error => {
    if (message.id === undefined || !message.method) return
    const reason = error.code === 401 ? 'Check MCP_KEY' : 'Check MCP_URL and network access'
    local.send({ jsonrpc: '2.0', id: message.id, error: { code: -32000, message: reason } })
      .catch(() => remote.close())
  })
}
process.stdin.once('end', () => remote.close())
await remote.start()
await local.start()
