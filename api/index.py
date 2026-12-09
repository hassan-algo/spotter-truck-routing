"""Vercel entry point: serves the Django API (backend/) as one Python function.

vercel.json rewrites every /api/* request here; Django then routes it by path.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

from config.wsgi import application  # noqa: E402

app = application
