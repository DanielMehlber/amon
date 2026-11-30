"""AMON - A lightweight anomaly-monitoring framework for static video scenes.

The package is organised into small subpackages:

- :mod:`amon.sources` — pluggable video sources (``VideoSource`` interface).
- :mod:`amon.detectors` — pluggable anomaly detectors (``Detector`` interface).
- :mod:`amon.runtime` — monitoring pipeline, aggregation, DB and media I/O.
- :mod:`amon.ui` — Panel UIs for reports and configuration tuning.
- :mod:`amon.export` — HTML/CSV session exporters.
- :mod:`amon.util` — shared helpers (preprocess, OCR, stats, scale, …).

See ``for-users.md`` and ``for-dev.md`` in the repository root.
"""

__version__ = "1.0.0"
