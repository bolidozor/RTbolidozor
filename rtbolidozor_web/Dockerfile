FROM --platform=$BUILDPLATFORM node:24-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

# The JS9 viewer: only the files it needs in the browser, at the commit that
# the Vue frontend has as a submodule.
FROM scratch AS js9
ADD https://github.com/ericmandel/js9.git#7dca3b96e2c71e20b2269eb375bb9e2ed62ce659 /

FROM nginx:1-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=js9 \
  /LICENSE /js9prefs.js /js9support.min.js /js9.min.js /js9plugins.js /js9worker.js \
  /js9support.css /js9.css /astroemw.js /astroemw.wasm \
  /usr/share/nginx/html/js9/
COPY --from=js9 /images /usr/share/nginx/html/js9/images
COPY --from=js9 /params /usr/share/nginx/html/js9/params
COPY --from=js9 /help /usr/share/nginx/html/js9/help
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
