FROM node:22-bookworm-slim AS build

WORKDIR /app
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web/index.html apps/web/tsconfig.json apps/web/vite.config.ts ./
COPY apps/web/src/ src/
ENV VITE_API_BASE_URL=/api
RUN npm run build

FROM nginx:1.28-alpine
COPY --from=build /app/dist/ /usr/share/nginx/html/
COPY infra/demo.nginx.conf /etc/nginx/conf.d/default.conf
