# RTbolidozor web

The React frontend of rtbolidozor.astro.cz. It replaced the Vue one, which stays in the git history up to
commit 45e458a.

```sh
npm ci
npm run dev                                       # data from the live site
BACKEND_URL=http://localhost:8888 npm run dev     # data from your own backend
```

| Command | What it checks |
| --- | --- |
| `npm run lint` | code style and React rules |
| `npm test` | calculations, addresses and pages, in jsdom |
| `npm run build && npm run test:e2e` | the built site on a phone, tablet and desktop: layout, accessibility, errors |
| `e2e/check-image.sh IMAGE` | the Docker image behind the site's nginx |

The first run of the browser tests needs `npx playwright install chromium`. With `SCREENSHOTS=directory` they also
save a picture of every page.

## Release

Every push to `nextgen` that changes this directory is tested and published by GitHub Actions as
`ghcr.io/bolidozor/bolidozor-web`, tagged `nextgen` and `sha-<commit>`.

On the server, in the repository's directory:

```sh
docker compose pull web && docker compose up -d --no-deps web && docker compose exec nginx nginx -s reload
```

nginx needs the reload because the new container can get another address. To run an older build, put its tag in front
of both `docker compose` commands for `web`, for example `WEB_TAG=sha-45e458a`.
