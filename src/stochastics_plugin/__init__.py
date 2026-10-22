"""stochastics-plugin: the USACE cloud-compute plugin around the Stochastics package (``stochastics``).

The plugin holds no science: every computation is a call into ``stochastics`` (distribution
``hydrostochastics``). This package holds the action registry (``stochastics_plugin.registry``), the payload
schemas and their validation, the exit-code mapping, checkpoint and resume, worker sizing, and the entry point
``stochastics-plugin`` that runs the cloud-compute SDK loop.
"""

__version__ = "0.1.0.dev0"
"""The plugin version (reported in every log line and checkpoint)."""

__all__ = ["__version__"]
