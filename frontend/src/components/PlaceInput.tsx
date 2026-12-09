import { useEffect, useId, useRef, useState } from "react";
import { searchPlaces, type Place } from "../api";

export interface PlaceValue {
  text: string;
  place: Place | null; // set once a suggestion is picked; plain text is geocoded by the API
}

interface Props {
  label: string;
  value: PlaceValue;
  onChange: (value: PlaceValue) => void;
  placeholder: string;
}

const DEBOUNCE_MS = 250;

/** A text box with place suggestions (an ARIA combobox). */
export default function PlaceInput({ label, value, onChange, placeholder }: Props) {
  const id = useId();
  const [suggestions, setSuggestions] = useState<Place[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const lastPicked = useRef(value.text);

  // Look up suggestions shortly after the user stops typing; cancel stale requests.
  useEffect(() => {
    const query = value.text.trim();
    if (query.length < 2 || query === lastPicked.current) {
      setSuggestions([]);
      return;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => {
      searchPlaces(query, controller.signal)
        .then((places) => {
          setSuggestions(places);
          setActive(-1);
          setOpen(true);
        })
        .catch(() => setSuggestions([])); // suggestions are optional; the API geocodes text too
    }, DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [value.text]);

  function pick(place: Place) {
    lastPicked.current = place.label;
    onChange({ text: place.label, place });
    setOpen(false);
  }

  function onKeyDown(event: React.KeyboardEvent<HTMLInputElement>) {
    if (!open || suggestions.length === 0) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      setActive((i) => (i + step + suggestions.length) % suggestions.length);
    } else if (event.key === "Enter" && active >= 0) {
      event.preventDefault();
      pick(suggestions[active]);
    } else if (event.key === "Escape") {
      setOpen(false);
    }
  }

  const listId = `${id}-list`;
  const showList = open && suggestions.length > 0;

  return (
    <div className="field place-input">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="text"
        role="combobox"
        aria-expanded={showList}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={active >= 0 ? `${id}-opt-${active}` : undefined}
        autoComplete="off"
        placeholder={placeholder}
        value={value.text}
        onChange={(e) => onChange({ text: e.target.value, place: null })}
        onKeyDown={onKeyDown}
        onFocus={() => suggestions.length > 0 && setOpen(true)}
        onBlur={() => setOpen(false)}
      />
      {showList && (
        <ul id={listId} role="listbox" className="suggestions">
          {suggestions.map((place, i) => (
            <li
              key={`${place.lat},${place.lon},${i}`}
              id={`${id}-opt-${i}`}
              role="option"
              aria-selected={i === active}
              // mousedown, not click, so the pick happens before the input's blur closes the list
              onMouseDown={(e) => {
                e.preventDefault();
                pick(place);
              }}
            >
              {place.label}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
