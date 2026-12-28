FROM node:22.23.4-alpine
WORKDIR /app/mcp
COPY mcp/package.json mcp/package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts
COPY mcp/src ./src
COPY frontend/package.json /app/frontend/
COPY frontend/src/lib/ /app/frontend/src/lib/
COPY api/shared/ /app/api/shared/
USER node
RUN node -e "import('./src/http.js')"
CMD ["node", "src/start-http.js"]
