# Local railway integration

Upstream: https://github.com/Joooook/12306-mcp (MIT), npm 12306-mcp 0.3.10.
The upstream license is distributed in node_modules/12306-mcp/LICENSE.

Install: npm ci --prefix services/railway --ignore-scripts
Start: node scripts/start-railway.mjs (from repository root)
Endpoint: http://127.0.0.1:12305/mcp

package-lock.json locks dependencies. The SDK override aligns HTTP transport and server protocol versions; Zod 4.6.6 resolves the constrained collection advisory. tools.schema.json is discovered from the running pinned service. This service performs read-only queries and is not an official 12306 service.
