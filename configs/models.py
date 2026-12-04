"""
Dynamic model importer to register every SQLAlchemy model across app modules.

Import this module before interacting with the ORM to ensure that all tables—
regardless of whether a domain keeps its models in ``models.py`` or a nested
``models/`` package—are loaded so cross-schema foreign keys can resolve.
"""

from __future__ import annotations

from collections.abc import Iterable
from importlib import import_module
from pathlib import Path

APPS_ROOT = Path(__file__).resolve().parents[1] / "apps"


def _iter_model_module_paths() -> Iterable[str]:
    """
    Yield dotted module paths for every models module/package we can find under nagi/apps.
    Supports both single-file `models.py` and package directories (`models/`).
    """
    for app_dir in APPS_ROOT.iterdir():
        if not app_dir.is_dir() or app_dir.name.startswith("__"):
            continue

        base_module = f"nagi.apps.{app_dir.name}.models"

        single_file = app_dir / "models.py"
        if single_file.is_file():
            yield base_module
            continue

        package_dir = app_dir / "models"
        if not package_dir.is_dir():
            continue

        init_file = package_dir / "__init__.py"
        if init_file.is_file():
            yield base_module
            continue

        for module_file in sorted(package_dir.glob("*.py")):
            if module_file.name == "__init__.py":
                continue
            yield f"{base_module}.{module_file.stem}"


for module_path in sorted(set(_iter_model_module_paths())):
    import_module(module_path)
