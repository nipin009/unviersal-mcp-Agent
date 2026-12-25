# Nexus UI: static build served by nginx, which also proxies /api to the API.
FROM node:22-alpine AS build
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM nginx:1.29-alpine
COPY infra/docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY infra/docker/headers.conf /etc/nginx/headers.conf
COPY --from=build /web/dist /usr/share/nginx/html
EXPOSE 80
