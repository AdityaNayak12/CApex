# Dev server for docker compose (target: dev). The default, last stage is the production image.
FROM node:22-alpine AS dev
WORKDIR /frontend
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
EXPOSE 5173
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0", "--port", "5173"]

FROM dev AS build
# Baked into the bundle and its Content-Security-Policy at build time.
ARG VITE_API_BASE_URL
ARG VITE_GOOGLE_CLIENT_ID
RUN test -n "$VITE_API_BASE_URL" || (echo "VITE_API_BASE_URL build arg is required" && exit 1)
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine AS prod
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /frontend/dist /usr/share/nginx/html
EXPOSE 8080
