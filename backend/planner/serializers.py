"""Request validation for the trip planner API."""

from datetime import timedelta

from django.utils import timezone
from rest_framework import serializers

from .domain.checkpoints import ALLOWED_INTERVALS_MI
from .services.geocoding import Place, search_places

MAX_DAYS_AHEAD = 7  # the forecast must still cover the trip plus the 48 h heatmap
MAX_LOAD_LB = 80_000


class PlaceField(serializers.Field):
    """Accepts {"label", "lat", "lon"} from the autocomplete, or plain text that we geocode."""

    def to_internal_value(self, data):
        if isinstance(data, str):
            if not data.strip():
                raise serializers.ValidationError("Enter a place.")
            matches = search_places(data, limit=1)
            if not matches:
                raise serializers.ValidationError(f"Could not find a place called '{data}'.")
            return matches[0]
        if isinstance(data, dict):
            try:
                lat, lon = float(data["lat"]), float(data["lon"])
            except (KeyError, TypeError, ValueError):
                raise serializers.ValidationError("A place needs numeric 'lat' and 'lon'.")
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise serializers.ValidationError("Coordinates are out of range.")
            return Place(str(data.get("label") or f"{lat:.4f}, {lon:.4f}"), lat, lon)
        raise serializers.ValidationError("Give a place name or an object with lat and lon.")

    def to_representation(self, value):
        return vars(value)


class TripRequestSerializer(serializers.Serializer):
    origin = PlaceField()
    destination = PlaceField()
    departure = serializers.DateTimeField()
    load_lb = serializers.FloatField(min_value=0, max_value=MAX_LOAD_LB)
    interval_mi = serializers.ChoiceField(choices=ALLOWED_INTERVALS_MI)

    def validate_departure(self, value):
        now = timezone.now()
        if value < now - timedelta(hours=1):
            raise serializers.ValidationError("Departure must not be in the past.")
        if value > now + timedelta(days=MAX_DAYS_AHEAD):
            raise serializers.ValidationError(f"Departure must be within {MAX_DAYS_AHEAD} days (forecast range).")
        return value

    def validate(self, attrs):
        o, d = attrs["origin"], attrs["destination"]
        if abs(o.lat - d.lat) < 1e-3 and abs(o.lon - d.lon) < 1e-3:
            raise serializers.ValidationError("Origin and destination are the same place.")
        return attrs
