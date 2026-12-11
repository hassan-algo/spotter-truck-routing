/**
 * Whether the first field should take focus when the page opens, so its caret blinks and shows
 * the form is ready to type in. Only with a mouse or trackpad (pointer: fine) on a wide screen:
 * on a phone, focusing a field would open the keyboard over the map.
 */
export function focusOnOpen(matches: (query: string) => boolean = (q) => window.matchMedia(q).matches): boolean {
  return matches("(pointer: fine)") && matches("(min-width: 861px)");
}
