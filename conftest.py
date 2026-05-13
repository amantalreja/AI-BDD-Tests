"""Project-wide pytest configuration."""

from __future__ import annotations

import os
import sys

# Ensure local project imports are stable across generated test modules.
PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
