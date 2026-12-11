"""PMC - Project Memory Core: long-term memory for software projects and the coding assistants that work on them."""

__version__ = "2.0.0"

from .memory import Memory, NotFound  # noqa: E402

__all__ = ["Memory", "NotFound", "__version__"]
