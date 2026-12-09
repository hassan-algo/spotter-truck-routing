import { formatTime } from "../format";

interface Props {
  start: string;
  hours: number;
  hour: number;
  onChange: (hour: number) => void;
}

const HOUR_MS = 3_600_000;

/** The 0-48 h forecast slider. It only changes a number; the map recolours the heatmap from data it already has. */
export default function HeatmapSlider({ start, hours, hour, onChange }: Props) {
  const time = new Date(new Date(start).getTime() + hour * HOUR_MS).toISOString();
  return (
    <div className="heat-slider">
      <div className="heat-slider-head">
        <label htmlFor="heat-hour">Corridor forecast</label>
        <output htmlFor="heat-hour">
          <strong>{formatTime(time)}</strong> <span className="muted">+{hour}h</span>
        </output>
      </div>
      <input id="heat-hour" type="range" min={0} max={hours} step={1} value={hour}
             onChange={(e) => onChange(Number(e.target.value))} />
      <div className="heat-ticks" aria-hidden>
        {[0, 12, 24, 36, 48].filter((h) => h <= hours).map((h) => <span key={h}>{h === 0 ? "Departure" : `+${h}h`}</span>)}
      </div>
    </div>
  );
}
