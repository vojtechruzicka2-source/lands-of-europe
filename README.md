# Lands of Europe

Imagined states as a layer on a real OpenStreetMap map. The states are built from an Excel workbook by merging
districts: Eurostat NUTS 2024 regions, whole countries outside NUTS, and local units where a NUTS region is divided.

- Map underneath: OpenFreeMap (OpenStreetMap data, no key), drawn by MapLibre GL JS 5.24.0
- The states layer: `page/map-data.json`, written by `pipeline/build.py`
- Live page: https://vojtechruzicka2-source.github.io/lands-of-europe/
- Repository: https://github.com/vojtechruzicka2-source/lands-of-europe (GitHub Pages serves the contents of `page/` from the `gh-pages` branch)
- Needs Python 3 with `openpyxl`, and `g++` once: the build compiles a small polygon tool the first time it runs.
  The page has no build step.

Pages hosted inside Claude cannot load map tiles from outside, so this page has to live on its own address. The older
artifact "Lands of Europe" on claude.ai is version 1, without a real map underneath.

## Updating the map from a new Excel file

1. Save the workbook as `data/Lands_of_Europe.xlsx`. It is kept out of the repository on purpose (`.gitignore`).
2. Run `python3 pipeline/build.py`. If it finds errors it lists them all and writes nothing.
3. Read the "things to check" it prints, and pass on anything new.
4. Run `python3 -m unittest discover tests`.
5. Commit to `main`, then publish: `git subtree split --prefix page -b gh-pages` and push `gh-pages`.

If `page/app.js` changed, raise the number in `app.js?v=…` in `page/index.html`, or browsers may keep the old copy for a while.
Keep `data/colours.json` in the commit, so states keep their colours next time.

## The workbook

| Tab | One row per | Matched by |
|---|---|---|
| `summary` | state: ID, LAND, LOCAL NAME, CAPITAL | |
| `NUTS3 data` | NUTS region | `NUTS` code; a shorter code takes every region that starts with it |
| `non-NUTS data` | country outside NUTS, whole (`LEVEL` "entire country") or by its units | `ISO` code; units by `NAME` |
| `sub-NUTS data` | local unit of a divided NUTS region | `NUTS3` code of the region and the unit's `LOCAL CODE` |

A row of `NUTS3 data` whose LAND is `parsed` is not a district itself: the rows of `sub-NUTS data` with its code divide
it. The build stops if a region is marked `parsed` without units, or a unit names a region that is not marked.

Units of a country in `non-NUTS data` (Bosnia and Herzegovina, Montenegro, North Macedonia) have no codes, so they
are matched by name in that country's boundary file. A part in brackets is ignored ("Bitola (Битола)" matches
"Bitola"), and where the file spells a name differently, `aliases` in `settings.json` says which unit it is.
Population and area are added up from the district rows, not measured from the shapes. An area of 0 is allowed (the
Vatican). Columns are found by their headings, so extra columns, like the links in `sub-NUTS data`, are ignored.

## Layout

| File | What it is |
|---|---|
| `settings.json` | Which tab goes with which boundary files, the Cyprus line, notes on incomplete states, opening view, credits |
| `data/capitals.csv` | Capital coordinates, looked up by the name in the CAPITAL column |
| `data/colours.json` | Written by the build; keeps colours stable between updates |
| `data/nuts3_2024_1m.topojson` | Eurostat NUTS 2024 level 3, 1:1M, shrunk with `--pack` |
| `data/national/*.topojson` | Local units and small countries, written by `pipeline/prepare_national.py` (below) |
| `pipeline/workbook.py` | Reads and checks the Excel file |
| `pipeline/geometry.py` | Shared borders, merging, simplifying, label positions, area checks |
| `pipeline/pieces.py` | Cuts NUTS regions into local units, fits small countries, stitches their borders to the neighbours |
| `pipeline/clip.cpp`, `clip.py` | Polygon operations, using the Clipper2 library in `pipeline/vendor/clipper2` (Boost licence) |
| `pipeline/prepare_national.py` | Turns downloaded national boundary files into `data/national/` |
| `pipeline/build.py` | Runs everything |
| `page/index.html`, `page/app.js` | The page |
| `page/map-data.json` | The states layer (written by the build) |
| `tests/test_pipeline.py` | Checks totals against Excel, the cut regions, and that bad data is refused |

If the NUTS file is missing, download `NUTS_RG_01M_2024_4326_LEVL_3.geojson` from
https://gisco-services.ec.europa.eu/distribution/v2/nuts/geojson and run
`python3 pipeline/build.py --pack FILE data/nuts3_2024_1m.topojson NUTS_ID CNTR_CODE`.

## How districts become states

Every border is stored once with the area on each side; borders with the same state on both sides are dropped.
Neighbours therefore share exactly the same line, with no gaps. Borders are simplified by at most 100 m, and islets
under 0.2 km² are left out.

**Divided regions.** A `parsed` region keeps its NUTS outline, so it still meets its neighbours exactly. Inside, it is
cut along the lines of the national file for its country: each unit takes the part of the region it covers. Where the
national outline and the NUTS outline differ (a few hundred metres at most, and the Swiss lakes, which the Swiss
districts leave out), the leftover goes to the nearest unit. The patch around the cut regions is then rebuilt from its
lines, so the new borders meet their neighbours point for point. The tests check that the units add up to the region
and that no stray line is left inside it.

**Countries given by units.** Montenegro and North Macedonia keep their NUTS outline and are cut along their
municipalities, like a divided region. Bosnia and Herzegovina is not in the NUTS file: its units together are fitted
into the gap its NUTS neighbours leave (`fit_km`), then cut the same way.

**Small countries.** Kosovo is in the NUTS file and is used from there. Andorra, San Marino and the Vatican fill the hole
the NUTS map leaves for them exactly. Monaco, Gibraltar, the Isle of Man, Jersey and Guernsey are widened into the sea,
where the map's water covers the extra and draws the real coast; their area is not checked against the sheet. The Faroe
Islands use the Eurostat 1:10M country outline. The widening for each is `fit_km` in `settings.json`.

**Serbia.** Its districts are Serbia's NUTS 3 regions: `nuts` under `RS` in `settings.json` gives the code for each
district name. A district marked `parsed` is cut into the rows whose LEVEL is "Municipality of <district>".

## National boundary files

| Country | Units | Source | Match |
|---|---|---|---|
| CZ | SO ORP | RÚIAN (ČÚZK), via github.com/miraysanver/cz-municipal-data `data/hranice/orp.geojson` | by name: RÚIAN codes differ from ČSÚ codes |
| SK | okresy | ZBGIS (ÚGKK SR), via github.com/drakh/slovakia-gps-data `GeoJSON/epsg_4326/districts_epsg_4326.geojson` | code |
| HU | járások | OpenStreetMap, via github.com/integralvision/geo-data-hungary `GeoJSON/l40-district` | KSH code, 3 digits |
| AT | Bezirke | Statistik Austria 2021, via github.com/ginseng666/GeoJSON-TopoJSON-Austria `2021/simplified-95` | code |
| CH | Bezirke | swisstopo swissBOUNDARIES3D 2014, via github.com/greenore/swiss-maps | BFS number; Graubünden's 2014 districts are today's regions and get the region numbers |
| EL | regional units | github.com/peterdsp/greece-prefectures-and-units | `aliases` in settings: GR-58 → 0303, GR-51 → 0301 |
| BA | FBiH cantons, RS municipalities, Brčko | geoBoundaries 2013 (public domain), via github.com/vvnikola3/popisna-mapa-cg `public/data/ba`; cantons joined from their municipalities; Stanari (2014) from OpenStreetMap relation 11507203 (`data/osm/stanari.geojson`), cut out of Doboj | name |
| ME | municipalities (25, with Tuzi and Zeta) | simplemaps (CC BY 4.0), Zeta from OpenStreetMap, via popisna-mapa-cg `public/data/me/geo-2023.json` | name |
| RS | municipalities of the divided districts | geoBoundaries and OpenStreetMap (ODbL), via popisna-mapa-cg `public/data/rs/geo-2022.json`; a city of several municipalities is one unit, "Grad Užice" | name; `Grad Novi Sad` under `aliases` |
| MK | municipalities (80) | geoBoundaries (CC BY 4.0), Kičevo as merged in 2013, via popisna-mapa-cg `public/data/mk/geo-2021.json` | name; three spellings under `aliases` |
| small countries | | Eurostat GISCO countries 2024, 1:10M | ISO code |

To add a country: download its file, add a `kind` to `prepare_national.py` that gives each unit a `code` and `name`,
run `python3 pipeline/prepare_national.py KIND SOURCE data/national/NAME.topojson`, and add the country under
`countries` of the sub-NUTS source in `settings.json` (of the non-NUTS source for a country outside NUTS), with
`"match": "name"`, `"digits"` or `"aliases"` if its codes or names need it. Ireland (counties), France and Greece
below NUTS 3 are next in the workbook's plans.

## How the layer sits on the map

`page/app.js` puts the state colours just below the map's `water` layer, so the sea, lakes, roads and place names stay on
top. Borders go below the first label layer, state names above everything. Names of the countries and provinces that the
states replace are hidden until "Today's countries" is switched on or the states are faded out completely.

## Adding any other country

Add its rows to `NUTS3 data` (Serbia has shapes in the NUTS file) or to `non-NUTS data`: whole, with its shape in
`data/national/small_countries.topojson`, or by units, with a boundary file for them as above (Moldova, Ukraine, the
United Kingdom and northern Cyprus are next in the workbook's plans). Add any new states and capitals. Remove the matching entry under `notes`
once a state is complete.

## Staying on NUTS 2024

The codes in the workbook are NUTS 2024. NUTS 2027 changes some of them, including all of Bulgaria's, so do not swap the
boundary file for a newer version without updating the codes.

## Credits

- © EuroGeographics for the administrative boundaries. Source: Eurostat/GISCO. Non-commercial use only; keep the credit visible.
- Local units: ČÚZK (Czechia); ÚGKK SR (Slovakia); © OpenStreetMap contributors via integralvision/geo-data-hungary, CC BY-SA (Hungary);
  Statistik Austria and Flooh Perlot, CC BY 4.0 (Austria); © swisstopo (Switzerland); Petros Dhespollari, MIT (Greece);
  geoBoundaries (Bosnia and Herzegovina, public domain; North Macedonia, CC BY 4.0); simplemaps, CC BY 4.0 (Montenegro);
  geoBoundaries and © OpenStreetMap contributors, ODbL (Serbia); © OpenStreetMap contributors, ODbL (Zeta, Stanari);
  prepared by vvnikola3/popisna-mapa-cg.
- Polygon operations: Clipper2 by Angus Johnson, Boost Software License.
- Map: OpenFreeMap © OpenMapTiles, data from OpenStreetMap.
