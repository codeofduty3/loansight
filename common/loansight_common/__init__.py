"""Code shared by the pipeline, the risk jobs, the API and the agents.

Anything two components must agree on lives here: gold and serving table schemas,
the ``serving/current.json`` format, release-month handling, and the label and
point-in-time feature logic.
"""

__version__ = "0.1.0"
