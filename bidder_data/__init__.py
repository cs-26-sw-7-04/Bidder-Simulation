"""Turns the AAU, Rye and Mexico datasets into one common format, with actual and 1 h-ahead forecast weather."""
from .build import build_site, load_site
from .sites import SITES

__all__ = ["build_site", "load_site", "SITES"]
