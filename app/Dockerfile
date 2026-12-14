# Pinned by digest (multi-arch index). Bump deliberately.
ARG NODE_IMAGE=node:22-alpine@sha256:2dcba0c1231f6aeb65339ab6c76a46f4c1e5f697de5a48243abdcbf50edbc498
ARG NGINX_IMAGE=nginxinc/nginx-unprivileged:1.27-alpine@sha256:65e3e85dbaed8ba248841d9d58a899b6197106c23cb0ff1a132b7bfe0547e4c0

# ---- build the Vue app ----
FROM ${NODE_IMAGE} AS build
WORKDIR /app
COPY package*.json ./
RUN npm ci --no-audit --no-fund
COPY . .
# Vite inlines env vars and the base path at build time, so both are baked in
# here rather than configured at runtime.
ARG VITE_API_BASE=/tbr/api
ARG BASE_PATH=/tbr/
ENV VITE_API_BASE=${VITE_API_BASE}
RUN npm run build -- --base=${BASE_PATH}

# ---- serve it: nginx as a non-root user on an unprivileged port ----
FROM ${NGINX_IMAGE}
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY security-headers.conf /etc/nginx/security-headers.conf
ARG VERSION=dev
ENV APP_VERSION=${VERSION}
EXPOSE 8080
