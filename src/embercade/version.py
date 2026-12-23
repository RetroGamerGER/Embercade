"""Embercade release and frontend branding."""

# Match the release tag without its leading "v". Used by setuptools, CLI and builds.
__version__ = "1.0.13"

# Frontend product identity is separate from packaging and upstream versions.
FRONTEND_PRODUCT_VERSION = "1.0"
FRONTEND_PRODUCT_LABEL = f"EMBERCADE {FRONTEND_PRODUCT_VERSION}"
