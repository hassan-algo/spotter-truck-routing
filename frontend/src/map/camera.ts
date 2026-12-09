/**
 * Whether a plan that has just reached the map should get the camera fitted to it.
 *
 * Normally only a new trip's plan does (awaitingTrip), after the fly-in the map started while it loaded.
 * But a plan can land before the map has loaded (the trip planned on page load, in a tab that is slow
 * to draw or opened in the background): the map then never saw the trip and never flew. That first
 * plan still gets framed, once.
 */
export function shouldFitPlan(awaitingTrip: boolean, sawTrip: boolean, framedUnseen: boolean): boolean {
  return awaitingTrip || (!sawTrip && !framedUnseen);
}
