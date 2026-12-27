# syntax=docker/dockerfile:1
# ResearchGPT V2 web app: the Vite build served by nginx, which also proxies
# /api and /health to the backend so the browser sees one origin (no CORS).
# Built from the repository root: docker build -f docker/frontend.Dockerfile .
FROM node:22-alpine AS build
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# Empty base URL: the app calls relative /api paths, served by nginx below.
ENV VITE_API_BASE_URL=""
RUN npm run build

FROM nginx:1.27-alpine
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /frontend/dist /usr/share/nginx/html
EXPOSE 80
