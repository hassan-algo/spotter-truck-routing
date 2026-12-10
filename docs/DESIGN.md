# Design notes

The request flow, the frontend's performance choices and the assumptions behind the rules. The overview, API and rule-to-code table are in the [README](../README.md).

## Request flow

0. The form (`frontend/src/validation.ts`) checks the same rules first and looks up typed places, so only a trip that can
   be planned is sent and the map flies only then. The API still checks everything itself.
1. `serializers.py` validates the input (places given and found, not the same, departure not in the past and within the forecast range, load 0–80,000 lb, interval 10/25/50).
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
variants are skipped once 20 s have passed. Errors come back as JSON: 422 when no road joins the two places (OSRM's `NoRoute`), 502 when a provider fails, 503 when one is rate-limited
(HTTP 429), 504 when the budget runs out, and the frontend turns each into plain advice.

## Frontend

- `components/MapView.tsx` creates the map once and adds every source and layer once. Later changes only call `setData`
  (new plan, a different selected route or the trucks) or repaint the heatmap canvas (slider).
- **Heatmap slider:** the heatmap is one tiny canvas, a pixel per grid point, that the map stretches over the corridor as a raster layer
  with linear resampling, so neighbouring points blend into a smooth surface instead of separate squares (`heatGrid()` and `heatPixels()`
  in `map/geojson.ts`). Moving the slider only repaints those few pixels in place (`putImageData`) and uploads the small texture; there is no
  new request, no new geometry and no layer rebuild, so the slider stays at the display's frame rate.
- Checkpoints are drawn as a circle layer on the GPU, not as DOM markers, so a 10-mile interval (hundreds of points) stays fast.
- **Truck position:** for the slider's time, each route's truck is at the mile reached between the two checkpoints whose ETAs surround
  that time, placed on the route's own line, so it follows the road rather than cutting across between checkpoints
  (`positionAt()` in `map/geojson.ts`). The three trucks are one GeoJSON source of three points, updated with `setData`.
- **Play:** the play button moves the slider on by a fraction of an hour every animation frame (4 forecast hours a second;
  1.5 with "Reduce motion" on), so the trucks glide instead of jumping an hour (up to 65 miles) at a time. The heatmap cross-fades
  between the two surrounding whole hours, so its colours change smoothly too. Playback stops when the last truck arrives; pausing finishes the glide at
  the next whole hour, and dragging the slider stops it at once (`playback.ts`).
- Low-risk grid points get only a faint tint, so the corridor always shows. Hovering the heatmap shows the wind, rain, snow and level of the grid point under the mouse for the slider's whole hour, from the data already loaded (`heatCellAt()`).
- The route cards and the form are memoised, so moving the slider re-renders only the slider and the map component.
- The autocomplete is debounced (250 ms) and cancels stale requests.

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
