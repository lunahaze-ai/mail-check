import warnings

__version__ = "5.5.12"

# pyproject.toml keeps Pika below 2.0, where this connection type is removed. Every server process
# loads this file first, so the notice stays out of the server window; other warnings still show.
warnings.filterwarnings("ignore", message="BlockingConnection is deprecated", category=DeprecationWarning)
