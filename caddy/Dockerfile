# Caddy with the Cloudflare DNS module, which the official image doesn't have.
FROM caddy:2.11-builder-alpine AS build
RUN xcaddy build --with github.com/caddy-dns/cloudflare@v0.2.4

FROM caddy:2.11-alpine
COPY --from=build /usr/bin/caddy /usr/bin/caddy
