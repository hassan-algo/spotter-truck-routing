from rest_framework.decorators import api_view
from rest_framework.response import Response

from .serializers import TripRequestSerializer
from .services.geocoding import search_places
from .services.http import Deadline, UpstreamError
from .services.routing import check_road
from .trip_planner import PLAN_BUDGET_S, TripRequest, plan_trip


def _upstream_failed(exc: UpstreamError) -> Response:
    """422 when no road joins the places, 502 for a failed provider, 503 when one is rate-limited, 504 when the plan ran out of time."""
    return Response({"error": str(exc)}, status=exc.status_code)


@api_view(["GET"])
def health(request):
    return Response({"status": "ok"})


@api_view(["GET"])
def geocode(request):
    try:
        places = search_places(request.query_params.get("q", ""))
    except UpstreamError as exc:
        return _upstream_failed(exc)
    return Response([vars(p) for p in places])


@api_view(["POST"])
def plan(request):
    serializer = TripRequestSerializer(data=request.data)
    try:
        serializer.is_valid(raise_exception=True)
        return Response(plan_trip(TripRequest(**serializer.validated_data)))
    except UpstreamError as exc:
        return _upstream_failed(exc)


@api_view(["POST"])
def route_check(request):
    """The same body as /plan; answers at once whether a road joins the two places (422 if not)."""
    serializer = TripRequestSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    trip = serializer.validated_data
    try:
        check_road((trip["origin"].lat, trip["origin"].lon), (trip["destination"].lat, trip["destination"].lon),
                   Deadline(PLAN_BUDGET_S))
    except UpstreamError as exc:
        return _upstream_failed(exc)
    return Response({"ok": True})
