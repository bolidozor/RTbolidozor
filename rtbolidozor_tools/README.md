# rtbolidozor_tools

Nástroje pro ruční správu indexace a detekce multibolidů.

## Automatické zpracování (django-Q)

Následující tasky běží automaticky přes django-Q worker (`bolidozor-worker` kontejner):

| Task | Interval | Popis |
|------|----------|-------|
| `tasks.file_index` | každých 15 min | Indexace nových souborů ze /storage do DB (posledních 2 hodiny) |
| `tasks.run_meteor_clusterer` | každých 15 min | Předběžné multibolidy z událostí, které ještě nemají přesný čas |
| `tasks.updateStationStatus` | každých 15 min | Aktualizace stavu stanic (viz níže) |
| `tasks.calibrate_time` | každou hodinu v :30 | Kalibrace času předchozí hodiny podle GPS značek (viz níže) |
| `tasks.check_time_calibration` | každou noc | Výpočet celého včerejšího dne znovu a oprava rozdílů |
| `tasks.match_gmn` | každých 6 hodin | Párování nahrávek s drahami z Global Meteor Network (viz níže) |
| `tasks.generate_statistics` | každou hodinu | Předgenerování statistik do cache |
| `tasks.weekly_reindex_and_backfill` | týdně | Zařadí `jobs.index_days`: indexace a doplnění parametrů za posledních 30 dní, každý den jako vlastní úloha |
| `tasks.index_history` | každých 30 min | Indexace starších dat, den po dni do minulosti (viz níže) |
| `tasks.match_history` | každých 30 min | Časy, multibolidy a párování s GMN u starších, už zaindexovaných dnů (viz níže) |
| `tasks.check_indexing` | každých 30 min | Kontrola, že se nové soubory dostávají do databáze (viz níže) |

Každý task je chráněn Redis zámkem — pokud ještě běží předchozí instance, nová se přeskočí.

Co právě běží a co čeká, ukazuje stránka [/portal/tasks/](https://rtbolidozor.astro.cz/portal/tasks/) (jen pro staff).
Úlohy i přepočty delšího období jde odtud spustit s parametry a ukončit.

### Starší data a kontrola indexace

`tasks.index_history` jde od 31. května 2026 do minulosti až k nejstaršímu roku na úložišti. Den projde jen jednou:
přidá soubory, které v databázi chybí, doplní délky z meta.csv a ověří, že jsou všechny čitelné soubory opravdu uložené.
Teprve pak pokračuje dalším dnem. Když se den nepovede, zkusí ho znovu při dalším spuštění a po třetím neúspěchu se
zastaví. Čeká také, když kontrola zjistí, že vázne indexace nových souborů. Indexují se jen stanice,
které jsou v databázi.

`tasks.match_history` jde za ní až do 1. ledna 2020: zkalibruje časy dne, znovu seskupí multibolidy a spáruje noc, která
ten den začíná. Dny a noci, kdy nahrávala jen jedna stanice, přeskočí a GMN se na ně neptá. Chyby řeší stejně.

`tasks.check_indexing` porovná soubory z posledních 5 hodin s databází. Když některý leží na úložišti déle než hodinu
a v databázi není, nebo indexace hodinu neproběhla, skončí chybou. Stanice, která nic neposílá, chyba není, jen se tak označí.

Stav všech tří ukazuje stránka [/portal/tasks/](https://rtbolidozor.astro.cz/portal/tasks/) v části Indexing. Odtud jde starší data
pozastavit (úlohy „Pause…“) i znovu spustit („Index older data“, „Match older data“). Stav je v `CachedStats` pod klíči
`index_history`, `match_history` a `index_check`.

### Stavy stanic

| Stav | Kdy nastane |
|------|-------------|
| `active` | poslední platný snímek je mladší než 1 den |
| `inactive` | poslední platný snímek je starý 1 až 7 dní a stanice neposílá ani jiná data |
| `offline` | poslední platný snímek je starší než 7 dní, nebo žádný není, a stanice neposílá ani jiná data |
| `error` | za poslední den přišlo aspoň 5 snímků a nejméně polovina z posledních 60 je prázdná nebo neúplná; nebo stanice za poslední den poslala data (třeba meta.csv), ale žádný platný snímek |
| `pending` | nová stanice; na `active` se přepne sama po prvních platných datech |
| `maintenance`, `retired`, `replaced` | nastavuje se jen ručně v adminu, automatika je nemění |

Když stanice přestane fungovat (`inactive`, `offline`, `error`) nebo se vrátí, stejný task pošle e-mail jejím správcům.

Rozhoduje čas pozorování z názvu souboru, takže doindexování starých dat stanici neoživí.
Když není připojené úložiště, stavy se nemění a task skončí chybou.

Datum `last_active` udržuje indexace. Pokud je starší než snímky v databázi, opraví ho jednorázově:

```bash
docker exec bolidozor-worker python3 manage.py fix_last_active
```

Ruční spuštění:

```bash
docker exec bolidozor-worker python3 manage.py shell -c \
  "from rtbolidozor_backend.tasks import updateStationStatus; print(updateStationStatus())"
```

### Kalibrace času

`UTC(n) = start_ms / 1000 + correction + n / sample_rate`, kde `start_ms` je čas z názvu souboru.
Opravy jsou v tabulce `RecordingTime`, události mají opravený začátek záznamu v `corrected_start_time`.
Původní `obs_start_time` se nemění.

| `time_source` | Význam |
|------|-------------|
| `gps` | GPS značka je přímo v záznamu |
| `gps_interp` | dopočteno mezi značkami v okolních záznamech |
| `ntp` | jen ze systémového času stanice, chyba asi 0,1 s |
| `estimate` | rychlý odhad při indexaci, nahradí ho hodinová kalibrace |
| `none` | čas se nepodařilo opravit |

Práh značky (`mark_threshold`) a prodleva zápisu (`write_delay`) se nastavují u stanice v adminu.
Odchylky obou hodin od GPS po hodinách: `/api/v1/timeStatistics/?station=ZEBRAK-R5&from=...&to=...`.
Události z posledních 31 dní bez opravy si hodinová úloha dopočítá sama.

Přepočet jednoho dne:

```bash
docker exec bolidozor-worker python3 manage.py shell -c \
  "from datetime import datetime, timezone; from rtbolidozor_backend.tasks import check_time_calibration as c; print(c(datetime(2026, 8, 12, tzinfo=timezone.utc)))"
```

### Multibolidy

Multibolid jsou aspoň tři stanice, jejichž záznamy s ověřeným časem začaly do 1 s od sebe, a aspoň jeden
trvá 0,5 s nebo déle.
Dokud má některý záznam jen rychlý odhad času, stačí 2 s, ale aspoň jeden musí být delší než 3 s. Předem se
srovná, že některé stanice začínají nahrávat později (`START_LAG`).
Multibolid vznikne i z každé shody s dráhou z GMN (viz níže), stačí dvě stanice a jakýkoli stupeň. Když některá
nahrávka už v multibolidu je, shoda se připojí k němu. Meze jsou na začátku souboru `multibolids.py`. Po kalibraci se dotčené období přepočítá a adresy zůstávají.

| Stav | Význam |
|------|-------------|
| `preliminary` | některý záznam má jen rychlý odhad času, nebo multibolid vznikl před zavedením kalibrace |
| `precise` | všechny záznamy prošly kalibrací |
| `cancelled` | po opravě času k sobě záznamy nepatří, nebo se spojil s jiným (`replaced_by`) |

Noční kontrola ukládá odhad počtu náhodných shod do `CachedStats` pod klíč `multibolid_chance`.

### Párování s GMN

`tasks.match_gmn` stáhne denní tabulky drah z [Global Meteor Network](https://globalmeteornetwork.org/data/)
(CC BY 4.0, bez klíče) a pro každou dráhu spočte, kdy a odkud dopadne odraz GRAVES ke každé stanici.
Hledá nahrávky, které začaly 0,3 až 3,2 s před odrazem, a to i mimo dráhu viděnou kamerami: 30 km před
začátkem a 20 km za koncem, ve výšce 60 až 140 km. V nahrávce pak změří rychlost hlavy podle Dopplera.

| Stupeň | Podmínka |
|------|-------------|
| `confirmed` | aspoň tři stanice a rychlost nejsilnější ozvěny do 5 % od GMN |
| `probable` | aspoň tři stanice, rychlost změřit nejde; mimo dráhu viděnou kamerami aspoň čtyři |
| `candidate` | ostatní: jen dvě stanice, jiná rychlost, nebo tři stanice mimo dráhu viděnou kamerami |

Páruje se jen se zkalibrovanými nahrávkami. Počítá se posledních 7 nocí, z posledních
30 nocí ty, kterým GMN změnila soubory (pozná se to podle času změny ve výpisu adresáře), a kterákoli starší
noc, ve které se změnily multibolidy. GMN přidává dráhy, mění je i jejich roj a některé ruší, a všechno se promítne i u nás. Jeden běh trvá nejvýš asi 40 minut, zbytek počká na další.
Počty shod i odhad náhodných jsou pro každou noc v `CachedStats` pod klíčem `gmn_nights`.

Nadmořská výška stanice se zadává v administraci u observatoře, jinak se počítá se 400 m.
API: `/api/v1/gmnMatch/` a `/api/v1/gmnMatch.csv` (filtry `from`, `to`, `shower`, `grade`).
Ruční spuštění:

```bash
docker exec bolidozor-worker python3 manage.py shell -c "from rtbolidozor_backend.tasks import match_gmn; print(match_gmn())"
```

Všechny noci od zvoleného data znovu: `match_gmn(since='2026-10-21')`, jen deset nocí od něj:
`match_gmn(since='2026-10-21', nights=10)`. Totéž jde spustit na `/portal/tasks/`.

Delší období páruje `match_days`, každou noc jako zvláštní úlohu. Období se dá rozdělit na několik řad, které běží vedle sebe:
`from rtbolidozor_backend import jobs; jobs.enqueue('match_days', 'jmeno', day='2026-06-01', last='2026-06-30')`.
Dotazy všech úloh na GMN jdou po sobě s odstupem 5 s; když GMN odpoví 429, počkají. Noc, která selže, se zkusí ještě dvakrát.

### Reporty multibolidů

`tasks.make_reports` každou půlhodinu připraví balíčky dat pro report na stránce multibolidu, s kamerami i bez
nich. Každý je ve složce `/storage/multibolids/<rok>/<měsíc>/<id multibolidu>/` (na serveru
`/storage/bolidozor/multibolids/`): `report.json` s měřením a obrázky spektrogramu, waveletu a I/Q každé
stanice, dohromady asi 200 KB. Obrázky jsou šedé, barvy jim dává až web (`src/lib/viridis.ts`). Na webu jsou na stejné adrese, dává je nginx serveru, a jsou veřejné.

Ozvěna hlavy se hledá přímo v `raws.fits` bez znalosti dráhy (`head_echo.py`). Měří se sklon poklesu kmitočtu
a čas, kdy protne nosnou. Krátká nebo pomalá hlava se hledá i do 900 Hz od nosné na obě strany, jen při
začátku stopy. U stanice, kde se nenajde, se hledá ještě jednou podle času a sklonu z jiné stanice
(`linked` v `report.json`). Rychlost v km/s se počítá jen u meteorů spárovaných s GMN.

Vedle toho je v balíčku `marks.json` s náhlými změnami signálu (`signal_marks.py`) a obrázek celého prohledaného
úseku každé stanice, dohromady asi 120 KB:

- přepnutí svazku GRAVES každých 1,6 s UTC a zpoždění, se kterým dorazilo ke stanici. Měří se na skoku ozvěny
  v amplitudě a fázi, takže jen když je v tu chvíli dost silná. `trusted: false` je skok slabý nebo v rozporu
  s jinou stanicí (rozdíl zpoždění nemůže být větší než vzdálenost stanic). Stanice bez GPS musí mít aspoň dva
  stejně posunuté skoky, z nich se spočítá i chyba jejích hodin (`late`),
- ztracené vzorky přijímače, značky GPS po 10 s a krátké rušení, které je jen na jedné stanici.

Tahle část má vlastní `MARKS_VERSION`: po jejím zvýšení se u hotových reportů dopočítá jen ona, asi 3 s na report.

Dělají se jen multibolidy ve stavu `precise`, vždy od nejnovějších: ty, které balíček nemají, a ty, kterým se od
jeho poslední kontroly změnily nahrávky nebo shoda s GMN. Balíček zrušeného multibolidu se smaže. Jeden report
trvá asi půl minuty výpočtu. Počítá se jich najednou 8, s nízkou prioritou; jiný počet nastaví proměnná
`REPORTS_PROCESSES` v `.env`. Smazaný balíček se udělá znovu sám. Když se některý
nepovede, zkusí se znovu po dni nebo po změně multibolidu. Kolik jich ještě čeká, je ve výsledku úlohy
(`waiting`). Ručně:

```bash
docker exec bolidozor-worker python3 manage.py make_reports --budget 1500 --processes 12
```

Plánovaný běh se mezitím přeskočí.

Všechno znovu, po změně výpočtu: zvýšit `VERSION` v `reports.py`. Jeden report znovu: `reports.make(multibolid, force=True)`.

### Oprava začátků starých snímků

Snímky zaindexované dříve mají jako začátek uložený čas zápisu souboru. Jednorázový příkaz je opraví
podle hlaviček, od naposledy zaindexovaných. Pouští se ručně po nasazení, nejlépe v tmuxu:

```bash
docker exec -it bolidozor-worker python3 manage.py fix_snapshot_times
```

Vypisuje postup a jde kdykoli přerušit (Ctrl+C), další spuštění pokračuje tam, kde skončil. Když běží
indexace nebo kalibrace času, počká. Zátěž jde snížit delší pauzou mezi dávkami, např. `--pause 1`.

Dokud snímek není opravený, API ukazuje začátek odhadnutý z obvyklé délky, takže stanice jsou proti sobě
správně. Platí to dál i pro snímky, jejichž soubor chybí.

Po dokončení jde smazat příkaz (`management/commands/fix_snapshot_times.py`), `fix_old_snapshots`
v `snapshot_times.py` a záznam `snapshot_time_fix` v `CachedStats`. Odhad (`shown_time` a podmínku
s `OLD_DURATION` ve `snapshots_between`) jde smazat, jen když nezbyly snímky bez použitelného souboru.

### Stav django-Q

```bash
docker exec bolidozor-worker python3 /tools/qstatus.py
```

---

## Ruční zpracování historických dat

Pokud potřebuješ zpracovat historická data (např. po výpadku nebo zpětně),
spusť oba kroky v pořadí: nejprve indexaci, pak hledání multibolidů.

### 1. Indexace souborů do DB

```bash
./reindex_history.sh YYYY-MM-DD [YYYY-MM-DD]
```

- První parametr: datum od (povinný)
- Druhý parametr: datum do (volitelný, výchozí = dnes)

Příklady:
```bash
# Od února 2026 do dnes
./reindex_history.sh 2026-02-01

# Konkrétní rozsah
./reindex_history.sh 2026-02-01 2026-04-30
```

Pro dlouhé období doporučujeme spustit ve screenu:
```bash
screen -dmS reindex bash -c './reindex_history.sh 2026-02-01 2>&1 | tee /tmp/reindex.log'
# Sledování průběhu:
tail -f /tmp/reindex.log
```

### 2. Hledání multibolidů

```bash
./run_multibolid_history.sh YYYY-MM-DD [YYYY-MM-DD]
```

Stejné parametry jako reindex_history.sh. Spouštět až po dokončení indexace.
Každý den se nejdřív zkalibruje čas, multibolidy se hledají podle opravených časů.

Příklady:
```bash
./run_multibolid_history.sh 2026-02-01
./run_multibolid_history.sh 2026-02-01 2026-04-30
```

---

## Ostatní skripty

| Soubor | Popis |
|--------|-------|
| `index_bh.py` | Jednorázová indexace pevně daného rozsahu |
| `file_structure_to_db.py` | Import struktury souborů do DB |
| `all_stations_to_retaired.py` | Přesun všech stanic do stavu retired |
| `backfill_duration.py` | Doplní chybějící `duration` u eventů z meta.csv souborů |

---

## Doplnění chybějící délky trvání (duration) u eventů

Mnoho eventů může mít `duration = NULL` z důvodu pořadí zpracování
(meta.csv byl zaindexován dříve než met.fits) nebo výpadku indexace.

Skript `backfill_duration.py` projde všechny eventy bez duration,
odvodí cestu k příslušnému hodinovému meta.csv souboru a doplní hodnotu.
Zpracovává po kombinacích **stanice × měsíc**, takže průběh je viditelný.

### Spuštění (doporučeno ve screenu — může trvat hodiny)

```bash
screen -dmS backfill_duration bash -c '
  docker exec bolidozor-worker python3 /tools/backfill_duration.py 2>&1 | tee /tmp/backfill_duration.log
'
# Sledování průběhu:
tail -f /tmp/backfill_duration.log
```

### Ukázka výstupu

```
Celkem eventu bez duration: 2294794
Kombinaci (stanice × mesic): 188

[1/188] ALFAPCE-R0 2024/01 — 20802 eventu → doplneno: 18500, bez CSV: 0, nenalezeno v CSV: 2302
[2/188] BPB-R1 2024/01 — 5310 eventu → doplneno: 5102, bez CSV: 208, nenalezeno v CSV: 0
...
=== HOTOVO ===
  Doplneno celkem:       ...
  Meta.csv nenalezeno:   ...   ← soubor neexistuje na disku
  Radek v CSV nenalezen: ...   ← met.fits v CSV chybí (záznam byl smazán apod.)
```

### Poznámka k `file_index`

`file_index` doplňuje duration pouze u **nových nebo změněných** meta.csv souborů.
Pokud met.fits přijde do DB až po zpracování meta.csv, duration zůstane NULL.
`backfill_duration.py` je určen právě pro zpětné doplnění těchto případů.
