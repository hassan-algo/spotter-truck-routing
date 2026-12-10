# Weather-Aware Truck Routing

[![CI](https://github.com/hassan-algo/spotter-truck-routing/actions/workflows/ci.yml/badge.svg)](https://github.com/hassan-algo/spotter-truck-routing/actions/workflows/ci.yml)

> **For reviewers**
> - **What it does:** finds 3 truck routes, rates the forecast wind, rain and snow at each checkpoint for the time the truck gets there (with the load rules), recommends the safest route, tags the hours-of-service stops where the trucks park, and shows a 0–48 h corridor heatmap.
> - **Live:** https://spotter-truck-routing-xi.vercel.app opens on a planned trip; each example has a link: [`?trip=denver-billings`](https://spotter-truck-routing-xi.vercel.app/?trip=denver-billings), [`?trip=cheyenne-slc`](https://spotter-truck-routing-xi.vercel.app/?trip=cheyenne-slc), [`?trip=ny-la`](https://spotter-truck-routing-xi.vercel.app/?trip=ny-la).
> - **Brief rules in code:** risk table and load rules `backend/planner/domain/risk.py`; checkpoints, ETAs and hours of service `backend/planner/domain/checkpoints.py`; ranking `backend/planner/domain/recommendation.py`; 3 routes `backend/planner/services/routing.py`; heatmap `backend/planner/domain/heatmap.py` and `frontend/src/components/MapView.tsx` ([full table](#how-the-rules-map-to-code)).
> - **Ranking:** fewest Severe miles, then fewest High miles, then lowest average risk, then shortest time. Average risks within 0.1 (0–4 scale) count as a tie, so time decides rather than a sliver of risk that a longer route's extra calm miles dilute.
> - **Tests:** `cd backend && python manage.py test` and `cd frontend && npm test`; [CI](.github/workflows/ci.yml) runs both, plus the type check and build, on every push. Design notes and assumptions: [docs/DESIGN.md](docs/DESIGN.md).

A React + Django web app that helps a truck driver pick the safest route between two places,
given the weather forecast along the way, the load weight and the travel time.

**Live app:** https://spotter-truck-routing-xi.vercel.app

**Walkthrough video:** _link added on submission_

![Denver to Billings with a 44,000 lb load: three routes, Route C recommended at +1h 37m driving over the fastest, with risk-coloured checkpoints, its 30-minute break tagged on the road and the corridor forecast heatmap](docs/planned-trip.png)

Enter an origin, a destination, a departure time and a load. The app:

1. finds 3 route options;
2. places a weather checkpoint every 10, 25 or 50 miles and estimates when the truck reaches each one, including hours-of-service breaks and rests;
3. reads the hourly forecast for that place at that time, and rates wind, rain and snow with the risk table and the load rules;
4. recommends a route by fewest Severe miles, then fewest High miles, then lowest average risk, then shortest time, warns when even the best route is not safe, and then suggests the earliest later departure that is;
5. draws the routes, the checkpoints (coloured by risk, with ETA and weather in a popup), the hours-of-service stops and route summaries
   on a map. Click a route card or anywhere near a route line to select it: the nearest route under the pointer wins, and only the selected
   route's checkpoints open popups;
6. marks each 30-minute break and 10-hour rest as a white ring on the road, named on the selected route, with its arrival and
   drive-on time on hover;
7. shows a weather-risk heatmap along the trip corridor with a forecast slider that also moves a truck along each route. The slider runs
   from departure to +48 h, or on to the last arrival when that is later (about 93 h for New York → Los Angeles), and a play button
   drives the trucks along their routes up to the arrival. Each truck parks at its stops for their full length, then drives on.

| Rest-stop tooltip | Checkpoint forecast popup |
| --- | --- |
| ![The 30-minute break on Route C, mile 450, with its arrival and drive-on time](docs/rest-stop.png) | ![Route C checkpoint at mile 425: ETA, wind, rain and snow at that hour, rated Low](docs/checkpoint-popup.png) |

The "Try:" buttons under the form plan an example trip in one click: two corridors where wind often matters for a heavy load
(Cheyenne → Salt Lake City, Denver → Billings) and one coast to coast (New York → Los Angeles).
The page opens on Denver → Billings; `?trip=cheyenne-slc`, `?trip=denver-billings` or `?trip=ny-la` opens on that example instead,
and `?trip=none` on an empty map.

## Running it locally

Requirements: Python 3.12+ and Node 20+.

```bash
# API (http://127.0.0.1:8000)
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cd backend
python manage.py test          # 74 tests
python manage.py runserver

# Frontend (http://localhost:5173), in a second terminal
cd frontend
npm install
npm test                       # 41 vitest tests
npm run dev                    # proxies /api to the Django server
```

No API keys are needed: every third-party service used is free and keyless.

## Architecture

```
frontend/   React + TypeScript (Vite), MapLibre GL on OpenFreeMap tiles
backend/    Django + Django REST Framework, no database
  planner/domain/     pure logic, no I/O: risk table, checkpoints, ranking, heatmap grid
  planner/services/   third-party APIs: routing, geocoding, weather (cached)
  planner/trip_planner.py   the one place that joins services and domain logic
  planner/views.py, serializers.py   the HTTP API and input validation
api/index.py  Vercel entry point that serves the Django WSGI app
```

## API

| Endpoint | Purpose |
| --- | --- |
| `GET /api/health` | Liveness check. |
| `GET /api/geocode?q=denver` | Place suggestions for the autocomplete. |
| `POST /api/plan` | The whole trip plan. |
| `POST /api/route-check` | Same body as `/api/plan`; answers in about a second whether a road joins the two places. |

`POST /api/plan` body:

```json
{
  "origin": {"label": "Chicago, Illinois, US", "lat": 41.8756, "lon": -87.6244},
  "destination": "Denver, CO",
  "departure": "2026-12-10T08:00:00-06:00",
  "load_lb": 44000,
  "interval_mi": 25
}
```

A place is either a picked suggestion (`label`, `lat`, `lon`) or plain text, which the API geocodes.
Bad input gets a 400 with one message per field (`{"departure": ["Departure must not be in the past."]}`): an empty or
unknown place, the same place at both ends, a departure more than an hour in the past or over 7 days ahead, a load outside
0–80,000 lb, an interval other than 10, 25 or 50. The form checks the same rules as you type and shows the message under the
field, with Plan routes disabled; typed text is looked up when you press Plan routes, so a place that cannot be found is
flagged at its field before any request is planned or the map moves.
Two places with no road between them (across the sea, or an island with no road or ferry link, such as Honolulu from
Los Angeles) get a 422 with a plain `{"error": ...}` message from both endpoints. The app asks `/api/route-check` while the
plan loads and only starts the map's fly-in once a road is found, so such a trip shows the message with no animation.
The response holds:

- `routes[]`: geometry as `[lon, lat]` pairs, distance, truck driving time, the number of 10-hour rests (`rest_stops`), arrival, the hours-of-service stops (`stops`: each 30-minute break and 10-hour rest with its mile, position and arrival; the map tags them and the trucks park there during Play), and the checkpoints
  (mile, position, ETA, driving time `driving_s`, wind/rain/snow, risk level 0–4 and the reasons), plus a summary with miles per risk level
  and the distance-weighted average risk;
- `recommendation`: the chosen route, the full ranking and, for every other route, the first criterion that separates it from the winner;
- `warning`: `null`, or a message when even the best route crosses No Travel weather ("Do not depart at this time") or Severe weather (a softer warning);
- `suggested_departure`: `null` when there is no warning; otherwise `{time, route_id, reason}` with the earliest later departure
  (whole hours, up to 48 h) at which the recommended route has no Severe or No Travel miles, or `time: null` and a reason when there is none;
- `heatmap`: a grid of points within 40 miles of any route, each with one risk value per hour from the departure hour to `hours`:
  48, or the hour of the last arrival when that is later (so 49 values on a short trip, 94 for New York → Los Angeles);
- `notes`: anything the user should know, e.g. when a third route had to be built from a via point.

How a plan request flows through the code, its time budget and the frontend's performance choices are in
[docs/DESIGN.md](docs/DESIGN.md).

## Third-party services and why

| Need | Service | Why |
| --- | --- | --- |
| Routing | [OSRM](https://project-osrm.org/) public servers (OpenStreetMap data) | Free, no key, returns route alternatives with per-segment distance and time, which the ETAs need. A second public OSRM server is tried if the first fails. |
| Geocoding | [Photon](https://photon.komoot.io/) (OpenStreetMap data), with [Open-Meteo geocoding](https://open-meteo.com/en/docs/geocoding-api) as the fallback | Free, no key, built for type-ahead search. Results are biased to North America. If Photon does not answer within 4 s or fails, Open-Meteo answers instead (it searches by name, so "Chicago, IL" searches Chicago and puts Illinois first). |
| Weather | [Open-Meteo](https://open-meteo.com/) forecast API | Free, no key, hourly wind, rain, showers and snowfall in mph and inches, and many locations in one request. |
| Map | [MapLibre GL JS](https://maplibre.org/) with [OpenFreeMap](https://openfreemap.org/) tiles | Open source, WebGL rendering, feature-state for cheap restyling, and free tiles with no key. |

## How the rules map to code

| Rule in the brief | Code | Tests |
| --- | --- | --- |
| Wind, rain and snow thresholds | `WIND_BANDS_MPH`, `RAIN_BANDS_IN_HR`, `SNOW_BANDS_IN_HR` and `classify()` in `backend/planner/domain/risk.py` | `tests/test_risk.py` (wind, rain and snow bands) |
| ≥ 55 mph → No Travel for any load | `Band(RiskLevel.NO_TRAVEL, 55)` in `WIND_BANDS_MPH` | `test_risk.py` |
| 45–54 mph + > 30,000 lb → No Travel; 35–44 mph + > 40,000 lb → Severe | `wind_level()` in `risk.py` | `test_risk.py` (each load rule, at and over the weight limit) |
| Sample every 10 / 25 / 50 miles at the truck's ETA | `place_checkpoints()`, `truck_durations()` and `with_rest_stops()` in `domain/checkpoints.py`; forecast lookup in `trip_planner.py` | `tests/test_checkpoints.py` (incl. hours of service and the stops list); `test_api.py` (each checkpoint uses the forecast hour nearest its ETA) |
| Recommendation order | `CRITERIA`, `ranking_key()` and `recommend()` in `domain/recommendation.py` | `tests/test_recommendation.py` (every tie-break) |
| 3 route options | `find_routes()` in `services/routing.py` | `test_api.py` (a shared road is not distinct, a parallel road is; variants that repeat a road or detour too far are rejected; a short trip and a single-corridor trip get 3 routes; spurs at the via point are cut out) |
| 0–48 h corridor heatmap | `domain/heatmap.py` and `_heatmap()` in `trip_planner.py`; slider in `frontend/src/components/MapView.tsx` | `test_api.py` (grid cap; 49 frames per cell, more when the arrival is past 48 h; end to end with fake routing and weather); `geojson.test.ts`, `heatmap.test.ts` and `playback.test.ts` (truck position at fractional hours and parked at stops, heatmap pixels and hover lookup, playback) |
| Weather data and provider limits | `services/weather.py`, `services/http.py` | `test_api.py` (parsing, 429 → 503, no call after the deadline) |

## Limits

- **Simplified hours of service.** See [Assumptions](docs/DESIGN.md#assumptions); the stops are placed exactly when the limit is reached, not at a real truck stop.
- **Car routing, capped speed.** The routes come from a car profile; truck restrictions (low bridges, weight limits, hazmat) are not considered. The 65 mph cap is an approximation.
- **Forecast resolution.** Weather is hourly and on a ~7-mile grid (coarser on very long trips, see below); conditions between checkpoints are represented by the nearest checkpoint.
- **Public, free services.** OSRM, Photon and Open-Meteo are rate-limited public endpoints. Open-Meteo's free tier allows about 600 locations a minute.
  A coast-to-coast trip at a 10-mile interval would need about 730, so one plan is capped at 280 locations (see [Request flow](docs/DESIGN.md#request-flow)).
  Trade-off: on such trips neighbouring checkpoints share one forecast cell of about 0.5° (roughly 27–35 miles), coarser than the 10-mile
  sampling; the checkpoints themselves and their ETAs keep the chosen spacing. If the provider still answers 429 (e.g. several plans in one minute),
  the API returns 503 "Weather provider is rate-limited; wait a minute or use 25/50 mi". Forecasts that arrived stay cached in memory
  per server instance (no Redis or paid plan, by design for this exercise).
- **Heatmap size.** The corridor grid is capped at 120 points, so on very long trips each cell covers a larger area.
- **No storage.** The API is stateless; the cache is in memory per server instance.

## Deployment

The app is one Vercel project. `vercel.json` builds the frontend into `frontend/dist` (served as static files) and rewrites
`/api/*` to `api/index.py`, which loads the Django WSGI app. Environment variables in production:

| Variable | Value |
| --- | --- |
| `DJANGO_DEBUG` | `0` (also the default when Vercel's `VERCEL` variable is set) |
| `DJANGO_SECRET_KEY` | a random secret (required when `DJANGO_DEBUG=0`) |
| `DJANGO_ALLOWED_HOSTS` | the deployment's host names, comma-separated |
