import type { Route } from "../api";
import { formatTime } from "../format";
import { RISK_COLORS, RISK_LABELS } from "../risk";

interface Props {
  start: string;
  hours: number; // 48, or more when a trip arrives later: the slider's end has every truck at its destination
  hour: number;
  route: Route | undefined; // the selected route, whose arrival the slider reports
  onChange: (hour: number) => void; // the user moved the slider
  playing: boolean;
  onPlay: () => void;
  onPause: () => void;
}

const HOUR_MS = 3_600_000;

/** Hour marks under the slider: every 12 h (24 h on a long trip), and the slider's end. */
function ticks(hours: number): number[] {
  const step = hours > 48 ? 24 : 12;
  const marks = [];
  for (let h = 0; h < hours; h += step) marks.push(h);
  if (hours - marks[marks.length - 1] < step / 2) marks.pop(); // too close to the end to label both
  return [...marks, hours];
}

/**
 * The forecast slider, with play/pause. It only changes a number; the map recolours the heatmap
 * from data it already has. While playing, `hour` is fractional: the trucks glide, the heatmap and
 * the label show the whole hour.
 */
export default function HeatmapSlider({ start, hours, hour, route, onChange, playing, onPlay, onPause }: Props) {
  const startMs = new Date(start).getTime();
  const wholeHour = Math.floor(hour);
  const time = new Date(startMs + wholeHour * HOUR_MS).toISOString();
  const destination = route?.checkpoints[route.checkpoints.length - 1];
  const arrived = route && destination && startMs + hour * HOUR_MS >= Date.parse(route.arrival);
  return (
    <div className="heat-slider">
      <div className="heat-slider-head">
        <button type="button" className="play" onClick={playing ? onPause : onPlay}
                aria-label={playing ? "Pause the forecast" : "Play the forecast"} title={playing ? "Pause" : "Play"}>
          <span className={playing ? "icon-pause" : "icon-play"} aria-hidden />
        </button>
        <label htmlFor="heat-hour">Corridor forecast</label>
        <output htmlFor="heat-hour">
          <strong>{formatTime(time)}</strong> <span className="muted">+{wholeHour}h</span>
        </output>
      </div>
      {/* A whole-hour step, except while a fractional hour is showing, which a step of 1 would snap. */}
      <input id="heat-hour" type="range" min={0} max={hours} step={Number.isInteger(hour) ? 1 : "any"} value={hour}
             onChange={(e) => onChange(Number(e.target.value))} />
      <div className="heat-ticks" aria-hidden>
        {ticks(hours).map((h) => (
          <span key={h} style={{ left: `${(h / hours) * 100}%` }}>{h === 0 ? "Departure" : `+${h}h`}</span>
        ))}
      </div>
      {route && destination && (
        <p className="heat-arrival" aria-live="polite">
          {arrived ? (
            <>
              Route {route.id} at the destination, arrived {formatTime(route.arrival)}:{" "}
              <span className="pill" style={{ background: RISK_COLORS[destination.level] }}>
                {RISK_LABELS[destination.level]}
              </span>{" "}
              {destination.wind_mph.toFixed(0)} mph wind
              {destination.rain_in_hr > 0 && `, ${destination.rain_in_hr.toFixed(2)} in/hr rain`}
              {destination.snow_in_hr > 0 && `, ${destination.snow_in_hr.toFixed(2)} in/hr snow`}
            </>
          ) : (
            <>Route {route.id} arrives {formatTime(route.arrival)}</>
          )}
        </p>
      )}
    </div>
  );
}
