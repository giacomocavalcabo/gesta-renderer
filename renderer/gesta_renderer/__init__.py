"""Gesta Renderer — deterministic renderer for Gesta Maps format.

Phase 3 skeleton: parse → validate → resolve → report.
SVG rendering arriverà in Phase 3.2.
"""

__version__ = "0.2.4"

from gesta_renderer.contestation_scanner import ContestationReport, scan_contestation
from gesta_renderer.disambiguation import DisambiguationReport, resolve_disambiguation
from gesta_renderer.loader import load_yaml
from gesta_renderer.registry import Registry, RegistryError
from gesta_renderer.validator import ValidationError, validate_document

__all__ = [
    "__version__",
    "ContestationReport",
    "DisambiguationReport",
    "Registry",
    "RegistryError",
    "ValidationError",
    "load_yaml",
    "resolve_disambiguation",
    "scan_contestation",
    "validate_document",
]
