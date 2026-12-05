# Сборка статики и раздача через nginx. Адреса задаются при сборке (CRA вшивает REACT_APP_*).
FROM node:20-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY public ./public
COPY src ./src
ARG REACT_APP_STAND_URL
ARG REACT_APP_CLIENT_ID
ARG REACT_APP_CLIENT_SECRET
ARG REACT_APP_AGENT_URL
ARG REACT_APP_STAND_TOKEN_URL
RUN npm run build

FROM nginx:1.27-alpine AS static
COPY --from=build /app/build /usr/share/nginx/html
EXPOSE 80

FROM static AS server
COPY nginx.server.conf /etc/nginx/conf.d/default.conf

FROM static AS local
