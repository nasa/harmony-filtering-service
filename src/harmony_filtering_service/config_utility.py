"""Utilities for loading filtering configuration from UMM-Var RelatedURLs."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from harmony_filtering_service.exceptions import FilteringUtilityError

FILTERING_CONFIG_TYPE = "SERVICE CONFIGURATION"
FILTERING_CONFIG_SUBTYPE = "FILTERING CONFIGURATION"
REQUIRED_METADATA_FIELDS = ("mission", "product", "config_type", "schema_version")


def _field(value: Any, *names: str, default: Any = None) -> Any:
    """Read a field from either a mapping or an object."""
    if isinstance(value, dict):
        for name in names:
            if name in value:
                return value[name]
        return default

    for name in names:
        if hasattr(value, name):
            return getattr(value, name)

    # Pydantic-style objects sometimes expose data only through model_dump().
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump()
        if isinstance(dumped, dict):
            for name in names:
                if name in dumped:
                    return dumped[name]

    return default


def get_variable_name(variable: Any) -> str:
    """Return the requested variable name from Harmony variable metadata."""
    name = str(_field(variable, "name", default="")).strip()
    if not name:
        raise FilteringUtilityError("Requested variable metadata does not contain a name.")
    return name


def find_filtering_config_url(variable: Any) -> str | None:
    """Return the variable's UMM-Var FILTERING CONFIGURATION RelatedURL.

    Harmony variable metadata may be represented as dictionaries or model objects,
    so this function intentionally accepts both forms.
    """
    variable_name = get_variable_name(variable)
    related_urls = _field(
        variable,
        "relatedUrls",
        "related_urls",
        "relatedURLs",
        default=[],
    ) or []

    for related_url in related_urls:
        subtype = str(_field(related_url, "subtype", default="")).strip().upper()
        url_type = str(_field(related_url, "type", default="")).strip().upper()

        if subtype != FILTERING_CONFIG_SUBTYPE:
            continue
        if url_type and url_type != FILTERING_CONFIG_TYPE:
            continue

        url = str(_field(related_url, "url", "href", default="")).strip()
        if not url:
            raise FilteringUtilityError(
                f"Variable '{variable_name}' has a FILTERING CONFIGURATION RelatedURL "
                "entry without a URL."
            )
        return url

    # No matching RelatedURL means this variable has not been curated for filtering.
    # Treat that as a pass-through case rather than a configuration error.
    return None


def validate_filtering_config(config: dict[str, Any]) -> None:
    """Validate the common structure required for an external filtering config."""
    metadata = config.get("metadata")
    if not isinstance(metadata, dict):
        raise FilteringUtilityError(
            "External filtering configuration must contain a top-level 'metadata' object."
        )

    missing = [
        field
        for field in REQUIRED_METADATA_FIELDS
        if not str(metadata.get(field, "")).strip()
    ]
    if missing:
        raise FilteringUtilityError(
            "External filtering configuration metadata is missing required field(s): "
            + ", ".join(missing)
        )

    if str(metadata["config_type"]).strip().lower() != "filtering":
        raise FilteringUtilityError(
            "External filtering configuration metadata.config_type must be 'filtering'."
        )

    filters = config.get("filters")
    if not isinstance(filters, dict):
        raise FilteringUtilityError(
            "External filtering configuration must contain a top-level 'filters' object."
        )

    if not isinstance(filters.get("pixel_filter"), list):
        raise FilteringUtilityError(
            "External filtering configuration filters.pixel_filter must be a list."
        )

    variable_exclusion = filters.get("variable_exclusion", {})
    if not isinstance(variable_exclusion, dict):
        raise FilteringUtilityError(
            "External filtering configuration filters.variable_exclusion must be an object."
        )
    excluded_variables = variable_exclusion.get("excluded_variables", [])
    if not isinstance(excluded_variables, list):
        raise FilteringUtilityError(
            "External filtering configuration "
            "filters.variable_exclusion.excluded_variables must be a list."
        )


def load_filtering_config(url: str, timeout: int = 30) -> dict[str, Any]:
    """Download, parse, and validate a filtering configuration JSON document."""
    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "harmony-filtering-service",
        },
    )

    try:
        with urlopen(request, timeout=timeout) as response:  # noqa: S310 - URL is curated metadata
            payload = response.read()
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise FilteringUtilityError(
            f"Unable to retrieve filtering configuration from '{url}': {exc}"
        ) from exc

    try:
        config = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FilteringUtilityError(
            f"Filtering configuration at '{url}' is not valid JSON: {exc}"
        ) from exc

    if not isinstance(config, dict):
        raise FilteringUtilityError(
            f"Filtering configuration at '{url}' must be a JSON object."
        )

    validate_filtering_config(config)
    return config


def _extract_level(short_name: str | None) -> str:
    """Extract an L-level generically from a collection short name.

    The match is based only on a generic L-level token (for example L2, L3,
    L3C, or L4) and contains no mission/product names.
    """
    if not short_name:
        return ""

    match = re.search(r"(?:^|[_-])L(\d+)[A-Z0-9]*(?=$|[_-])", short_name, flags=re.IGNORECASE)
    return match.group(1) if match else ""


def metadata_from_filtering_config(
    config: dict[str, Any],
    short_name: str | None = None,
    version_id: str | None = None,
) -> dict[str, str]:
    """Build processing metadata without any collection/product registry.

    Mission and product are authoritative in the external filtering config.
    Runtime level/version come from Harmony collection metadata when available.
    TEMPO filename parsing in ``core.process_products`` remains unchanged and may
    replace these runtime values for TEMPO granules.
    """
    validate_filtering_config(config)
    external_metadata = config["metadata"]

    return {
        "instrument": str(external_metadata["mission"]).strip(),
        "product": str(external_metadata["product"]).strip(),
        "level": _extract_level(short_name),
        "version": str(version_id or ""),
        "timestamp": "",
        "sequence": "",
    }


def prepare_filtering_config(config: dict[str, Any]) -> dict[str, Any]:
    """Adapt external config to the keyed structure expected by ``process_products``.

    Product identity is read from ``metadata.product`` in the external JSON; no
    collection/product name is hardcoded in service source code.
    """
    validate_filtering_config(config)
    product_type = str(config["metadata"]["product"]).strip()
    return {product_type: {"filters": config["filters"]}}
