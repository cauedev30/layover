# The web page: a static site built with Node and served by nginx.
FROM node:24-alpine AS build
WORKDIR /app

# Layer 1: the dependencies. It changes only when package.json or package-lock.json change.
COPY package.json package-lock.json ./
RUN npm ci

COPY . .
# The visitor's browser calls the API, not this container, so this is the API's address as the browser
# sees it. It is public by design (it ends up in the page's JavaScript).
ARG NEXT_PUBLIC_API_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
RUN npm run build

FROM nginx:1.31-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/out /usr/share/nginx/html
EXPOSE 3000
