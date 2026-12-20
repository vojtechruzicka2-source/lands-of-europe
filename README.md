# Lands of Europe

173 imagined states as a layer on a real OpenStreetMap map. The states are built from an Excel workbook by merging
Eurostat NUTS 2024 districts.

- Map underneath: OpenFreeMap (OpenStreetMap data, no key), drawn by MapLibre GL JS 5.24.0
- The states layer: `page/map-data.json`, written by `pipeline/build.py`
- Live page: https://vojtechruzicka2-source.github.io/lands-of-europe/
- Repository: https://github.com/vojtechruzicka2-source/lands-of-europe (GitHub Pages serves the contents of `page/` from the `gh-pages` branch)
- Needs Python 3 with `openpyxl`. The page has no build step.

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

## Layout

| File | What it is |
|---|---|
| `settings.json` | Which tab goes with which boundary file, the Cyprus line, notes on incomplete states, opening view |
| `data/capitals.csv` | Capital coordinates, looked up by the name in the CAPITAL column |
| `data/colours.json` | Written by the build; keeps colours stable between updates |
| `data/nuts3_2024_1m.topojson` | Eurostat NUTS 2024 level 3, 1:1M, shrunk with `--pack` (in the repository; too big for the Claude project) |
| `pipeline/workbook.py` | Reads and checks the Excel file |
| `pipeline/geometry.py` | Shared borders, merging, simplifying, label positions, area checks |
| `pipeline/build.py` | Runs everything |
| `page/index.html`, `page/app.js` | The page |
| `page/map-data.json` | The states layer (written by the build) |
| `tests/test_pipeline.py` | Checks totals against Excel and that bad data is refused |

If the boundary file is missing, download `NUTS_RG_01M_2024_4326_LEVL_3.geojson` from
https://gisco-services.ec.europa.eu/distribution/v2/nuts/geojson and run
`python3 pipeline/build.py --pack FILE data/nuts3_2024_1m.topojson NUTS_ID CNTR_CODE`.

## How districts become states

Each row's code is matched to the NUTS 3 shapes that start with it, so `NL13` or `EE0` covers all the level 3 areas
inside it. Every border is stored once with the area on each side; borders with the same state on both sides are dropped.
Neighbours therefore share exactly the same line, with no gaps. Borders are simplified by at most 100 m, and islets
under 0.2 km² are left out.

Population and area are added up from the district rows. They are not measured from the shapes.

## How the layer sits on the map

`page/app.js` puts the state colours just below the map's `water` layer, so the sea, lakes, roads and place names stay on
top. Borders go below the first label layer, state names above everything. Names of the countries and provinces that the
states replace are hidden until "Today's countries" is switched on or the states are faded out completely.

## Adding a country tab (Ireland, Slovakia, Czechia)

1. The tab needs the same headings as `NUTS data`. Its `NUTS` column holds the national code.
2. Remove that country's rows from `NUTS data`. The build stops if a country is in two tabs.
3. Shrink the boundary file (longitude/latitude GeoJSON):
   `python3 pipeline/build.py --pack in.geojson data/ireland.topojson CODE_PROPERTY`
4. Add to `sources` in `settings.json`:
   `{"sheet": "Ireland", "boundaries": "data/ireland.topojson", "id_property": "CODE_PROPERTY", "country_code": "IE", "match": "exact"}`

Not built yet: lining up the outer border of such a file with its NUTS neighbours. Without it, thin gaps or overlaps show
along that border, and the states on either side are not recognised as neighbours when colours are chosen. Build this with
the first real file. It matters for Slovakia and Czechia, and hardly for Ireland.

## Adding any other country

Add its rows to a tab as above, with any new states and capitals. Serbia, Montenegro, North Macedonia and Kosovo already
have shapes in the NUTS file. Remove the matching entry under `notes` once a state is complete.

## Staying on NUTS 2024

The codes in the workbook are NUTS 2024. NUTS 2027 changes some of them, including all of Bulgaria's, so do not swap the
boundary file for a newer version without updating the codes.

## Credits

- © EuroGeographics for the administrative boundaries. Source: Eurostat/GISCO. Non-commercial use only; keep the credit visible.
- Map: OpenFreeMap © OpenMapTiles, data from OpenStreetMap.
