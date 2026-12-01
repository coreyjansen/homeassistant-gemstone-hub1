"""Load the pure-Python integration modules without running the package __init__.

custom_components/gemstone_hub1/__init__.py imports Home Assistant, which the
pure tests do not install. This module registers a synthetic package named
ghub1_pure whose __path__ points at the integration directory, then imports
protocol and library through it, so their relative imports still resolve.
"""

from __future__ import annotations

import importlib
import importlib.machinery
import importlib.util
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_DIR = PROJECT_ROOT / "custom_components" / "gemstone_hub1"
PATTERNS_JSON = PACKAGE_DIR / "patterns.json"
ROOT_PATTERNS_JSON = PROJECT_ROOT / "gemstone-patterns.json"

PACKAGE_NAME = "ghub1_pure"


def _ensure_package() -> None:
    existing = sys.modules.get(PACKAGE_NAME)
    if existing is not None and list(getattr(existing, "__path__", [])) == [
        str(PACKAGE_DIR)
    ]:
        return
    spec = importlib.machinery.ModuleSpec(PACKAGE_NAME, None, is_package=True)
    spec.submodule_search_locations = [str(PACKAGE_DIR)]
    package = importlib.util.module_from_spec(spec)
    sys.modules[PACKAGE_NAME] = package


_ensure_package()

protocol = importlib.import_module(f"{PACKAGE_NAME}.protocol")
library = importlib.import_module(f"{PACKAGE_NAME}.library")

__all__ = [
    "PACKAGE_DIR",
    "PATTERNS_JSON",
    "PROJECT_ROOT",
    "ROOT_PATTERNS_JSON",
    "library",
    "protocol",
]
