# Image of the web entry point: the built frontend served by Caddy, which also
# proxies the API. Build from the repository root: docker build -f docker/web.Dockerfile .

FROM node:22-alpine AS build
RUN npm install --global pnpm@10
WORKDIR /frontend
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN --mount=type=cache,target=/root/.local/share/pnpm/store \
    pnpm install --frozen-lockfile
COPY frontend ./
RUN pnpm build

FROM caddy:2.11.7-alpine
COPY docker/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /frontend/dist /srv
