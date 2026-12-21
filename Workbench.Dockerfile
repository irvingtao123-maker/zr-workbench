FROM node:24-bookworm-slim@sha256:32e57b5784e8875d2cc0112dcaf13f9100f2d0d9446187808738e99aee29a5a2 AS dependencies
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY workbench/package*.json ./
RUN npm ci --include=optional --no-audit --no-fund

FROM dependencies AS build
COPY workbench/next.config.mjs workbench/tsconfig.json ./
COPY workbench/layout.tsx ./app/layout.tsx
COPY overlay/product-workbench.tsx ./app/page.tsx
COPY overlay/project-context.ts ./app/
COPY overlay/processing-message.ts overlay/folder-processing.tsx overlay/folder-processing.css ./app/
COPY overlay/product-admin.tsx ./app/admin/page.tsx
COPY overlay/managed-files.tsx overlay/space-sync.tsx overlay/product.css overlay/admin.css overlay/files.css overlay/cloud-evidence.tsx ./app/
COPY overlay/followup-board.tsx overlay/followup.css overlay/my-project-tasks.tsx ./app/
COPY overlay/case-*.js overlay/case-*.ts overlay/case-*.tsx overlay/case-*.css ./app/
COPY overlay/workboard-* ./app/
COPY overlay/project-follow.* ./app/
COPY overlay/legal-register* ./app/
COPY overlay/project-register.tsx overlay/register.css overlay/review-file.tsx overlay/asset-*.tsx overlay/asset-*.ts overlay/asset-*.css ./app/
COPY overlay/asset-chart/ ./app/asset-chart/
COPY overlay/review-page.tsx overlay/investigation* overlay/reconciliation* overlay/report-desk.* overlay/model-permission.tsx ./app/
RUN npm run build

FROM node:24-bookworm-slim@sha256:32e57b5784e8875d2cc0112dcaf13f9100f2d0d9446187808738e99aee29a5a2
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 HOSTNAME=0.0.0.0 PORT=3000
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
USER node
CMD ["node","server.js"]
