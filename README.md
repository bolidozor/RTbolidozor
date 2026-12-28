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

Writing needs a user who is allowed to change that kind of record. Registration is open, so a new account can only
read: give the user the permission (for example "Can change event") in the admin and create a token for it there.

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

