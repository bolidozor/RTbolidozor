# RTbolidozor
A real-time meteor event visualiser in web browser. 


## Metadata

Events, multi-station events, stations, observatories and snapshots have a `metadata` field for any JSON object up to
16 KB. It is **public**: the web and the API show it to everyone. Indexing and time calibration never change it, and
when two multi-station events merge, the remaining one gets the keys of both.

It can be edited in the admin, or through the API:

```sh
URL=https://rtbolidozor.astro.cz/api/v1/metadata/event/123/    # or multiStationEvent, station, observatory, snapshot
curl $URL
# adds or changes the sent keys and keeps the others, null deletes a key
curl -X PATCH $URL -H "Authorization: Token $TOKEN" -H "Content-Type: application/json" -d '{"reviewed": true, "old": null}'
# PUT replaces everything
```

Writing needs a user who is allowed to change that kind of record: give the user the permission (for example "Can
change event") in the admin and create a token for it there.

## Station managers

Anybody can sign in with GitHub at `/portal/account/`, but a new account can only read the data and rate multibolids. An administrator assigns stations
to it in the admin, at the station or at the user; a station can have more managers and a manager more stations.

Managers see the state of their stations, edit the name, location and metadata, and switch a station to maintenance or
retire it. They get an e-mail when a station stops working and when it works again, at most one in 6 hours for each
station. Administrators can write to managers under Announcements in the admin. Everyone can turn the e-mails off.
Managers are not shown on the web or in the API.

Administrators keep their passwords and can connect GitHub to their account at `/portal/account/`. Accounts are never joined
only because the name or e-mail address is the same.

The GitHub OAuth app needs the callback address `https://rtbolidozor.astro.cz/account/github/login/callback/`.

## Portal

All pages drawn by Django are under `/portal/`: data, tasks, `/portal/account/` and `/portal/admin/`. The old addresses
`/admin/`, `/account/` and `/internal/` redirect there; only the GitHub callback and unsubscribing still work at the
old ones.

Everybody who is signed in can page through the data: multibolids, meteors, GMN matches, snapshots, files and stations.
Links to edit them appear only to staff who may change them.

**Stars.** Every multibolid has 0 to 5 stars. The automatic rating is the sum of four parts: stations (3: 1, 4: 1.5,
5 or more: 2), verified times of all recordings (0.5), a match with GMN (candidate 0.5, probable 1, confirmed 1.5) and a
measured head echo (one station 0.5, more 1). It is computed when it is shown, so it is always up to date. Everybody who
is signed in has one vote at `/portal/multibolid/<id>/` and can change it or take it back. The result is an average in
which the automatic rating counts as two votes. The rules are in `rating.py`.
The list can be filtered by stars and by the number of stations with a measured head echo. That number is copied from the
reports to the database after each run of the reports, or by `manage.py count_heads`.

Staff also see `/portal/tasks/`, refreshed every 3 seconds: what the server is working on, what waits and what has
finished. Every staff account can start and stop tasks.

- **Start:** only the tasks listed in `jobs.py`, with checked parameters. Recomputing a longer period runs one day per
  task, and each day puts the next one in the queue, so stopping the running one stops the rest.
- **Stop:** the task gets 20 seconds to clean up and release its lock, then its process and all processes it started are
  killed. It is not repeated.
- **Started outside the queue:** Python commands started by hand in the worker container. Work in other containers or
  directly on the server is not shown.

The worker runs `manage.py worker`, which is the queue (`qcluster`) with the reports for this page. When it does not
report, the page says so.

**One multibolid:** staff can process a single multibolid again with the button "Process again" on its page on the web and
in the portal. It makes the report anew even when it is finished, and it does not wait for `make_reports`, which uses
only one worker of the queue.

**Logs:** the page of a task shows what the task prints, also while it runs. The worker keeps one file per task in
`/data/task_logs` (on the server `/data/bolidozor/django/task_logs`) and copies all of them to `docker logs`. A log over
2 MB loses its beginning. Logs are deleted after 30 days, or when the queue forgets the task: it keeps the last 250
successful ones.

### Marking heads by hand

At `/portal/marks/` staff look at spectrograms of single recordings, say whether they see the echo of a head, only a
trail or nothing, and draw a line along the head. The server then measures the slope in the I/Q recording around the
line, also close to the carrier and below it, and shows the result only after the answer is saved. Nothing in the
reports or in the detector uses the marks yet.

- **What comes next:** mostly multibolids where the detector found the head at some stations only; one picture in five
  is random. Only the random ones tell how many heads the detector misses. "Mark heads" in the table of multibolids
  goes through one multibolid.
- **No number:** when a line drawn over noise would be as strong, or when a steady trail fits better.
- **Data:** each answer is one row, with why the picture was shown (`origin`). The admin exports them under Head marks.
  Points are `[sample of the recording at 96 kHz, shift from GRAVES in Hz]`, so a new calibration of the clock does not
  move them.

## Server

`docker compose up -d --build` starts everything. Secrets are not in this public repository: they are read from
`/data/bolidozor/.env`.

| Variable | Meaning |
| --- | --- |
| `DJANGO_SECRET_KEY` | required; `python3 -c "import secrets; print(secrets.token_urlsafe(50))"`. A new one signs everybody out. |
| `DJANGO_DATABASE_NAME`, `DJANGO_DATABASE_USER`, `DJANGO_DATABASE_PASSWORD` | database login |
| `SITE_URL` | public address, `https://rtbolidozor.astro.cz` unless set |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | OAuth app for signing in; without them nobody new can sign in |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USER`, `EMAIL_PASSWORD` | SMTP server; without `EMAIL_HOST` no e-mails are sent |
| `EMAIL_SECURITY` | `starttls` (default, port 587), `ssl` (port 465) or `none` |
| `EMAIL_FROM` | sender, for example `Bolidozor <address>` |
| `DJANGO_DEBUG` | `1` shows error details in the browser; only for development |

Versions of Python packages are pinned in `rtbolidozor_backend/requirements.txt`. To update them, change
`requirements.in` if needed and run the command from the first lines of `requirements.txt` with `--upgrade`.

The database is PostgreSQL 18 in `/data/bolidozor/postgres18`. `rtbolidozor_tools/upgrade_postgres.sh` moved it from
version 13 and never changes the old directory.

## Instalace na stanici

mkdir ~/repos && cd ~/repos
sudo apt-get install python-websocket
git clone https://github.com/bolidozor/RTbolidozor.git RTstation
cd RTstation && git checkout station

### uprava radio-observeru:

do souboru /src/BolidRecorder.cpp před (********METEOR DETECTED********) (řádek ...) přidat:

				cout << "met;" << t << ";"
					 << noise_ << ";"
					 << peakFreq_ << ";"
					 << magnitude_ << ";"
					 << peakFreq_ - (maxDetectFq_ - minDetectFq_) / 4 << ";"
					 << peakFreq_ + (maxDetectFq_ - minDetectFq_) / 4 << ";"
					 << 0 << ";"
					 << fftSamplesToRaw(nextSnapshot_.length) << "#" << endl;


a ve složce radio-observer zkompilovat pomocí make. 
do souboru start.sh přidat za radio-obrerver "| python ~/repos/RTstation/RTstation.py"


## Instalace na server
sudo apt-get install python-websocket python-tornado python-jinja2 python-matplotlib python-mpld3 python-requests-oauthlib python-svgwrite python-mysqldb $

