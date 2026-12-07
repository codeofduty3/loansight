"""Rules and tiers, the hidden-risk model, retraining, the 14-release check, the watchlist and fairness.

Functions here take and return tables (DuckDB or pandas) so Airflow tasks in ``pipeline/``
can call them directly and tests can run them on the fixture.
"""

__version__ = "0.1.0"
