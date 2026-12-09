# Weather-Aware Truck Routing

A React + Django web app that helps a truck driver pick the safest route between two places,
given the weather forecast along the way, the load weight and the travel time.

**Live app:** https://spotter-truck-routing-xi.vercel.app

**Demo video:** _Loom link to come_

![Cheyenne to Salt Lake City with an 80,000 lb load: three routes, Route B recommended at +1h 24m driving over the fastest, with risk-coloured checkpoints and the corridor forecast heatmap](docs/planned-trip.png)

Enter an origin, a destination, a departure time and a load. The app:

1. finds 3 route options;
2. places a weather checkpoint every 10, 25 or 50 miles and estimates when the truck reaches each one, including hours-of-service breaks and rests;
3. reads the hourly forecast for that place at that time, and rates wind, rain and snow with the risk table and the load rules;
4. recommends a route by fewest Severe miles, then fewest High miles, then lowest average risk, then shortest time, warns when even the best route is not safe, and then suggests the earliest later departure that is;
5. draws the routes, the checkpoints (coloured by risk, with ETA and weather in a popup) and route summaries on a map;
6. shows a weather-risk heatmap along the trip corridor with a forecast slider that also moves a truck along each route. The slider runs
   from departure to +48 h, or on to the last arrival when that is later (about 93 h for New York → Los Angeles), and a play button
   drives the trucks along their routes up to the arrival.

The "Try:" buttons under the form plan an example trip in one click: two corridors where wind often matters for a heavy load
(Cheyenne → Salt Lake City, Denver → Billings) and one coast to coast (New York → Los Angeles).

## Running it locally

Requirements: Python 3.12+ and Node 20+.

```bash
# API (http://127.0.0.1:8000)
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cd backend
python manage.py test          # 71 tests
python manage.py runserver

# Frontend (http://localhost:5173), in a second terminal
cd frontend
npm install
npm test                       # 14 vitest tests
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

### API

| Endpoint | Purpose |
| --- | --- |
| `GET /api/health` | Liveness check. |
| `GET /api/geocode?q=denver` | Place suggestions for the autocomplete. |
| `POST /api/plan` | The whole trip plan. |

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
The response holds:

- `routes[]`: geometry as `[lon, lat]` pairs, distance, truck driving time, the number of 10-hour rests (`rest_stops`), arrival, and the checkpoints
  (mile, position, ETA, wind/rain/snow, risk level 0–4 and the reasons), plus a summary with miles per risk level
  and the distance-weighted average risk;
- `recommendation`: the chosen route, the full ranking and, for every other route, the first criterion that separates it from the winner;
- `warning`: `null`, or a message when even the best route crosses No Travel weather ("Do not depart at this time") or Severe weather (a softer warning);
- `suggested_departure`: `null` when there is no warning; otherwise `{time, route_id, reason}` with the earliest later departure
  (whole hours, up to 48 h) at which the recommended route has no Severe or No Travel miles, or `time: null` and a reason when there is none;
- `heatmap`: a grid of points within 40 miles of any route, each with one risk value per hour from the departure hour to `hours`:
  48, or the hour of the last arrival when that is later (so 49 values on a short trip, 94 for New York → Los Angeles);
- `notes`: anything the user should know, e.g. when a third route had to be built from a via point.

### Request flow

1. `serializers.py` validates the input (departure within the forecast range, load 0–80,000 lb, interval 10/25/50).
2. `services/routing.py` asks OSRM for alternatives. When it returns fewer than 3, it routes through points pushed sideways
   off the trip (both sides, at 1/3, 1/2 and 2/3 of the way, 12%, 25% and 40% of the trip's length out, 3–150 mi), cuts out any spur
   (road driven out and back to touch the via point), and keeps a variant only if it is at most 1.5× the fastest time and shares at most 80% of
   its length with routes already kept. Only if fewer than 3 pass are the limits relaxed, to 1.8× / 85%, then 2.2× / 90%.
3. `domain/checkpoints.py` caps each road segment at 65 mph (a truck, not the car profile) and places checkpoints at mile 0,
   every N miles and at the destination. Each ETA is the departure plus the driving time to it plus the hours-of-service stops
   before it (`with_rest_stops()`: a 30-minute break after 8 hours of driving, a 10-hour rest after 11).
4. `domain/heatmap.py` builds the corridor grid; the grid gets coarser until it has at most 120 points, so a long trip costs the same as a short one.
5. `services/weather.py` fetches the forecast for every checkpoint and every heatmap point in batched Open-Meteo calls
   (100 locations per request). Every location is snapped to a 0.1° grid and collected in a set, so checkpoints of any route and heatmap
   points that fall in the same cell share one forecast; forecasts are cached for 30 minutes. Each checkpoint uses the forecast hour nearest its ETA.
   One plan asks for at most 280 locations: when a long trip would need more, the grid gets coarser (0.2°, 0.3° …) for that plan.
6. `domain/risk.py` rates the weather; `domain/recommendation.py` summarises and ranks the routes and sets the warning.

**Time budget.** Each plan has a 40-second budget (`Deadline` in `services/http.py`), well inside Vercel's 60-second limit.
Every outside call times out after 8 s and is retried at most once; no call starts after the budget is spent; via-point
variants are skipped once 20 s have passed. Errors come back as JSON: 502 when a provider fails, 503 when one is rate-limited
(HTTP 429), 504 when the budget runs out, and the frontend turns each into plain advice.

### Frontend

- `components/MapView.tsx` creates the map once and adds every source and layer once. Later changes only call `setData`
  (new plan or a different selected route) or `setFeatureState` (slider).
- **Heatmap slider:** the heatmap cells are built as GeoJSON once per plan, with the cell index as the feature id.
  Moving the slider only sets a `risk` feature-state on each cell; the fill colour and opacity are read from that state in the
  layer's paint expression. No new request, no new geometry, no layer rebuild, so the slider stays at the display's frame rate.
- Checkpoints are drawn as a circle layer on the GPU, not as DOM markers, so a 10-mile interval (hundreds of points) stays fast.
- **Truck position:** for the slider's time, each route's truck is at the mile reached between the two checkpoints whose ETAs surround
  that time, placed on the route's own line, so it follows the road rather than cutting across between checkpoints
  (`positionAt()` in `map/geojson.ts`). The three trucks are one GeoJSON source of three points, updated with `setData`.
- **Play:** the play button moves the slider on by a fraction of an hour every animation frame (4 forecast hours a second;
  1.5 with "Reduce motion" on), so the trucks glide instead of jumping an hour (up to 65 miles) at a time. The heatmap still steps
  by whole hours, and only recolours when the hour changes. Playback stops when the last truck arrives; pausing finishes the glide at
  the next whole hour, and dragging the slider stops it at once (`playback.ts`).
- Low heatmap cells are transparent. Hovering a cell shows its wind, rain, snow and level for the slider's hour, from the data already loaded.
- The route cards and the form are memoised, so moving the slider re-renders only the slider and the map component.
- The autocomplete is debounced (250 ms) and cancels stale requests.

## Third-party services and why

| Need | Service | Why |
| --- | --- | --- |
| Routing | [OSRM](https://project-osrm.org/) public servers (OpenStreetMap data) | Free, no key, returns route alternatives with per-segment distance and time, which the ETAs need. A second public OSRM server is tried if the first fails. |
| Geocoding | [Photon](https://photon.komoot.io/) (OpenStreetMap data), with [Open-Meteo geocoding](https://open-meteo.com/en/docs/geocoding-api) as the fallback | Free, no key, built for type-ahead search. Results are biased to North America. If Photon does not answer within 4 s or fails, Open-Meteo answers instead (it searches by name, so "Chicago, IL" searches Chicago and puts Illinois first). |
| Weather | [Open-Meteo](https://open-meteo.com/) forecast API | Free, no key, hourly wind, rain, showers and snowfall in mph and inches, and many locations in one request. |
| Map | [MapLibre GL JS](https://maplibre.org/) with [OpenFreeMap](https://openfreemap.org/) tiles | Open source, WebGL rendering, feature-state for cheap restyling, and free tiles with no key. |

## Assumptions

- **Band edges.** The table's ranges share end points (e.g. rain 0.10–0.25 and 0.25–0.50). A value on a shared edge goes to the
  higher band (exactly 0.25 in/hr of rain is High; exactly 25 mph of wind is Moderate). Where the table says ">" for No Travel
  (rain > 1.00, snow > 3.0) the edge value itself stays Severe. Wind ≥ 55 mph is No Travel, as written.
- **Load rules** use strict "over": 45–54 mph with a load over 30,000 lb is No Travel; 35–44 mph with a load over 40,000 lb is Severe.
  Exactly 30,000 lb at 50 mph stays Severe.
- **Weather inputs.** Wind is the 10 m wind speed (gusts are not used, since the table says wind speed). Rain is rain plus showers;
  snow is the snowfall depth per hour. A checkpoint's level is the worst of its wind, rain and snow levels.
- **Miles per level.** Each checkpoint stands for the road that is closer to it than to any other checkpoint, so each route's miles add up to its length
  and a route is not penalised for having more checkpoints.
- **Ranking.** Exactly the brief's order: fewest Severe miles, fewest High miles, lowest average risk, shortest travel time. One precondition
  is added in front: a route with any No Travel miles ranks behind every route without them (fewest No Travel miles first).
  Among routes with no No Travel miles this is the brief's order unchanged. Miles are compared at 0.1 mi and averages at 0.01, so rounding noise never decides.
  Averages within 0.1 of each other (on the 0–4 scale) count as equal, so a much slower route cannot win on a sliver of average risk
  that its extra calm miles dilute; travel time then decides, and the reason says so: "Same Severe/High miles and similar average risk (…); shorter travel time (…)".
  When the recommended route is slower than another, its reason and card show the cost, e.g. "+3h 36m driving".
- **No safe route.** If even the best route has No Travel miles, the app says "Every option crosses No Travel weather. Do not depart at this time." in a red banner
  and labels that route "Least risky" instead of "Recommended". If it has Severe miles (but no No Travel), a softer warning is shown.
- **Suggested departure.** With a warning, the planner re-scores the same routes for departures 1, 2 … 48 h later, using forecasts it already
  fetched (only more hours, no more locations), and the banner offers the earliest one with no Severe or No Travel miles ("Use this time"
  re-plans with it). If none exists in the window, it says so and names the least risky route now.
- **Hours of service (simplified).** A 30-minute break after 8 hours of driving and a 10-hour rest after 11 hours of driving, repeated.
  The 14-hour on-duty window, the 70-hour / 8-day cycle, loading time and the sleeper-berth split are not modelled. The route card shows
  the driving time, and the arrival includes the stops ("incl. N × 10 h rest").
- **The third route.** OSRM often returns only 2 alternatives on long trips (Chicago → Denver is one). The third option is then built
  by routing through points to the side of the main route (see Request flow), and the response says so in `notes`. If the road network has no reasonable third option even with the relaxed limits, fewer routes are shown, with a note.
- **Truck speed.** The public routing servers use a car profile, so every segment is capped at 65 mph for the ETA.
- **Times.** The departure is sent with the browser's UTC offset; ETAs are shown in the viewer's time zone. Each checkpoint uses the forecast hour nearest its ETA.
- **Departure window.** From 1 hour ago to 7 days ahead, so the forecast covers the trip and the 48-hour heatmap.

## How the rules map to code

| Rule in the brief | Code | Tests |
| --- | --- | --- |
| Wind, rain and snow thresholds | `WIND_BANDS_MPH`, `RAIN_BANDS_IN_HR`, `SNOW_BANDS_IN_HR` and `classify()` in `backend/planner/domain/risk.py` | `tests/test_risk.py` (wind, rain and snow bands) |
| ≥ 55 mph → No Travel for any load | `Band(RiskLevel.NO_TRAVEL, 55)` in `WIND_BANDS_MPH` | `test_risk.py` |
| 45–54 mph + > 30,000 lb → No Travel; 35–44 mph + > 40,000 lb → Severe | `wind_level()` in `risk.py` | `test_risk.py` (each load rule, at and over the weight limit) |
| Sample every 10 / 25 / 50 miles at the truck's ETA | `place_checkpoints()`, `truck_durations()` and `with_rest_stops()` in `domain/checkpoints.py`; forecast lookup in `trip_planner.py` | `tests/test_checkpoints.py` (incl. hours of service); `test_api.py` (each checkpoint uses the forecast hour nearest its ETA) |
| Recommendation order | `CRITERIA`, `ranking_key()` and `recommend()` in `domain/recommendation.py` | `tests/test_recommendation.py` (every tie-break) |
| 3 route options | `find_routes()` in `services/routing.py` | `test_api.py` (a shared road is not distinct, a parallel road is; variants that repeat a road or detour too far are rejected; a short trip and a single-corridor trip get 3 routes; spurs at the via point are cut out) |
| 0–48 h corridor heatmap | `domain/heatmap.py` and `_heatmap()` in `trip_planner.py`; slider in `frontend/src/components/MapView.tsx` | `test_api.py` (grid cap; 49 frames per cell, more when the arrival is past 48 h; end to end with fake routing and weather); `geojson.test.ts` and `playback.test.ts` (truck position at fractional hours, playback) |
| Weather data and provider limits | `services/weather.py`, `services/http.py` | `test_api.py` (parsing, 429 → 503, no call after the deadline) |

## Limits

- **Simplified hours of service.** See Assumptions; the stops are placed exactly when the limit is reached, not at a real truck stop.
- **Car routing, capped speed.** The routes come from a car profile; truck restrictions (low bridges, weight limits, hazmat) are not considered. The 65 mph cap is an approximation.
- **Forecast resolution.** Weather is hourly and on a ~7-mile grid (coarser on very long trips, see below); conditions between checkpoints are represented by the nearest checkpoint.
- **Public, free services.** OSRM, Photon and Open-Meteo are rate-limited public endpoints. Open-Meteo's free tier allows about 600 locations a minute.
  A coast-to-coast trip at a 10-mile interval would need about 730, so one plan is capped at 280 locations (see Request flow).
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
