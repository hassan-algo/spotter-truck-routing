// Play/pause for the forecast slider: moves a fractional hour forward on each animation frame,
// so the trucks glide along their routes. The heatmap reads the whole hour (Math.floor).
import { useCallback, useEffect, useRef, useState } from "react";

export const HOURS_PER_SECOND = 4;
export const REDUCED_HOURS_PER_SECOND = 1.5; // "Reduce motion": the same glide, slower

/** The hour after `elapsedMs` of playback at `rate`, never past `stopAt`, and whether it got there. */
export function advance(hour: number, elapsedMs: number, rate: number, stopAt: number): { hour: number; done: boolean } {
  const next = hour + (elapsedMs / 1000) * rate;
  return next >= stopAt ? { hour: stopAt, done: true } : { hour: next, done: false };
}

/** Where Play starts: from the start again once playback has reached its end. */
export function playFrom(hour: number, end: number): number {
  return hour >= end ? 0 : hour;
}

/**
 * Plays `hour` from where it is up to `end`. Pausing lets the glide finish at the next whole hour
 * (well under a second), so the slider, the heatmap and the trucks agree on where it stopped.
 * `stop` ends it at once, for a drag on the slider or a new plan.
 */
export function usePlayback(hour: number, end: number, onChange: (hour: number) => void) {
  const [playing, setPlaying] = useState(false);
  const frame = useRef(0);
  const stopAt = useRef(end);
  const hourRef = useRef(hour);
  const onChangeRef = useRef(onChange);
  hourRef.current = hour;
  onChangeRef.current = onChange;

  const stop = useCallback(() => {
    cancelAnimationFrame(frame.current);
    frame.current = 0;
    setPlaying(false);
  }, []);

  const play = useCallback(() => {
    cancelAnimationFrame(frame.current);
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const rate = reduced ? REDUCED_HOURS_PER_SECOND : HOURS_PER_SECOND;
    stopAt.current = end;
    let current = playFrom(hourRef.current, end);
    onChangeRef.current(current);
    let last = performance.now();
    const tick = (now: number) => {
      const step = advance(current, Math.min(now - last, 100), rate, stopAt.current); // a hidden tab does not leap ahead
      last = now;
      current = step.hour;
      onChangeRef.current(current);
      if (step.done) {
        frame.current = 0;
        setPlaying(false);
      } else {
        frame.current = requestAnimationFrame(tick);
      }
    };
    frame.current = requestAnimationFrame(tick);
    setPlaying(true);
  }, [end]);

  const pause = useCallback(() => {
    setPlaying(false);
    if (frame.current) stopAt.current = Math.min(Math.ceil(hourRef.current), stopAt.current);
  }, []);

  useEffect(() => stop, [stop]); // never leave a frame running after unmount
  useEffect(() => stop(), [end, stop]); // a new plan

  return { playing, play, pause, stop };
}
