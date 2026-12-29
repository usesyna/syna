# syntax=docker/dockerfile:1.27
# Image of the web entry point: the built frontend served by Caddy, which also
# proxies the API. Build from the repository root: docker build -f docker/web.Dockerfile .

# The bundle is the same on every platform: it is built on the builder's own.
FROM --platform=$BUILDPLATFORM node:26.15.1-alpine AS build
ARG PNPM_VERSION=12.18.0
RUN npm install --global --no-audit --no-fund pnpm@${PNPM_VERSION}
WORKDIR /frontend
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN --mount=type=cache,id=syna-pnpm-store,target=/pnpm/store \
    pnpm install --frozen-lockfile --store-dir /pnpm/store
COPY frontend ./
# Type checks run in CI; the image only needs the bundle.
RUN pnpm exec vite build \
    && mkdir -p /caddy/data/caddy /caddy/config/caddy

FROM caddy:2.11.9-alpine
# Caddy runs as an unprivileged user: its binary may bind ports 80 and 443, and it
# writes certificates and state only under /data/caddy and /config/caddy.
COPY --from=build --chown=10001:10001 /caddy/data/caddy /data/caddy
COPY --from=build --chown=10001:10001 /caddy/config/caddy /config/caddy
COPY docker/Caddyfile /etc/caddy/Caddyfile
# Outside the served root (/srv), so the web server never exposes it.
COPY LICENSE /usr/share/licenses/syna/LICENSE
COPY --from=build /frontend/dist /srv
ENV SYNA_SITE_ADDRESS=:80
USER 10001:10001
HEALTHCHECK --interval=10s --timeout=5s --start-period=10s --retries=5 \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:2019/config/"]
