import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js'
import { TOOLS } from './tools.js'
import { WRITE_TOOLS } from './write-tools.js'

// The same tool schemas, labels and error format on both transports. With stdio
// the handlers use their normal filesystem defaults. HTTP supplies a fresh API
// snapshot per call, including an explicit null for a profile without data.
export function createToolServer({ readState, writes = true, writeOptions } = {}) {
  const server = new McpServer({ name: 'opengym', version: '0.1.0' })
  for (const tool of writes ? [...TOOLS, ...WRITE_TOOLS] : TOOLS) {
    const readOnly = TOOLS.includes(tool)
    server.registerTool(tool.name, {
      description: tool.description,
      inputSchema: tool.schema,
      annotations: { readOnlyHint: readOnly },
    }, async (params) => {
      try {
        const context = readOnly ? await readState?.() : writeOptions
        const result = await tool.handler(params || {}, context)
        return { content: [{ type: 'text', text: JSON.stringify(result, null, 2) }] }
      } catch (e) {
        return { isError: true, content: [{ type: 'text', text: (e.code || 'ERROR') + ': ' + e.message }] }
      }
    })
  }
  return server
}
