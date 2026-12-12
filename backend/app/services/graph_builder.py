"""Memory backend dispatcher — graph builder.
Selects Zep Cloud or Graphiti implementation based on Config.MEMORY_BACKEND.
"""
from ..config import Config

if Config.MEMORY_BACKEND == 'zep':
    from ._backends.zep.graph_builder import GraphBuilderService, GraphInfo  # noqa: F401

    class BuildPaused(Exception):
        """Never raised by the Zep backend (it has no pause)."""
else:
    from ._backends.graphiti.graph_builder import BuildPaused, GraphBuilderService, GraphInfo  # noqa: F401

__all__ = ['BuildPaused', 'GraphBuilderService', 'GraphInfo']
