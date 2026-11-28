"""Hide secret fields before the user configuration is written to a file or a log.

``ConfigManager.dump_to_yaml`` writes the whole configuration to the run's output
folder, and ``ConfigManager.print_config`` logs it. Both used to include
``server.api_key`` in plain text. Every dump of the configuration goes through
``redact_secrets`` first.
"""

from __future__ import annotations

from typing import Any

# Field names whose value is a credential, wherever they appear in the config tree.
SECRET_FIELD_NAMES = frozenset({"api_key"})

REDACTED = "***redacted***"


def redact_secrets(data: Any) -> Any:
    """Return a copy of ``data`` (dicts, lists and scalars from ``model_dump``) with
    every secret field replaced by ``REDACTED``. An empty or missing value stays
    as it is, so the dump still shows whether a key was set."""
    if isinstance(data, dict):
        return {
            key: (
                REDACTED
                if key in SECRET_FIELD_NAMES and data[key] not in (None, "")
                else redact_secrets(value)
            )
            for key, value in data.items()
        }
    if isinstance(data, list):
        return [redact_secrets(item) for item in data]
    return data
