# Web client: static build served by nginx, which also proxies /api to the app service.
FROM node:22-slim AS build
WORKDIR /app/web
COPY web/package.json web/package-lock.json ./
COPY web/api/package.json ./api/
COPY web/client/package.json ./client/
RUN npm ci --workspace client
COPY web/client ./client
RUN npm run build --workspace client

FROM nginx:1.27-alpine
COPY web/client/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/web/client/dist /usr/share/nginx/html
