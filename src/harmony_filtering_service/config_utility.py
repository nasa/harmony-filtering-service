"""Utilities for loading filtering configuration from UMM-Var RelatedURLs."""

from __future__ import annotations

import json
import random
import re
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from harmony_filtering_service.exceptions import FilteringUtilityError

FILTERING_CONFIG_TYPE = "SERVICE CONFIGURATION"
FILTERING_CONFIG_SUBTYPE = "FILTERING CONFIGURATION"
REQUIRED_METADATA_FIELDS = ("mission", "product", "config_type", "schema_version")
COMPARISON_OPERATORS = {
    "greater-than",
    "less-than",
    "greater-than-or-equal-to",
    "less-than-or-equal-to",
    "equal-to",
    "not-equal-to",
    "in",
}
ARITHMETIC_OPERATORS = {"add", "subtract", "multiply", "divide"}
SUPPORTED_OPERATORS = COMPARISON_OPERATORS | ARITHMETIC_OPERATORS
AND_FIELDS = {"criteria_var_AND", "operator_AND", "threshold_AND"}


def _field(value: Any, name: str, default: Any = None) -> Any:
    """Read a non-None field from either a mapping or an object."""
    if isinstance(value, dict):
        result = value.get(name, default)
    else:
        result = getattr(value, name, default)
    return default if result is None else result


def get_variable_name(variable: Any) -> str:
    """Return the requested variable name from Harmony variable metadata."""
    name = str(_field(variable, "name", default="")).strip()
    if not name:
        raise FilteringUtilityError("Requested variable metadata does not contain a name.")
    return name


def find_filtering_config_url(variable: Any) -> str | None:
    """Return the variable's UMM-Var FILTERING CONFIGURATION RelatedURL."""
    variable_name = get_variable_name(variable)
    related_urls = _field(variable, "relatedUrls", default=[]) or []

    for related_url in related_urls:
        subtype = str(_field(related_url, "subtype", default="")).strip().upper()
        url_type = str(_field(related_url, "type", default="")).strip().upper()

        if subtype != FILTERING_CONFIG_SUBTYPE:
            continue
        if url_type and url_type != FILTERING_CONFIG_TYPE:
            continue

        url = str(_field(related_url, "url", default="")).strip()
        if not url:
            raise FilteringUtilityError(
                f"Variable '{variable_name}' has a FILTERING CONFIGURATION RelatedURL "
                "entry without a URL."
            )
        return url

    # No matching RelatedURL means this variable has not been curated for filtering.
    # Treat that as a pass-through case rather than a configuration error.
    return None


def _require_nonempty_string(rule: dict[str, Any], field: str, rule_number: int) -> str:
    value = rule.get(field)
    if not isinstance(value, str) or not value.strip():
        raise FilteringUtilityError(
            f"Filter rule {rule_number} must contain a non-empty '{field}' field."
        )
    return value.strip()


def _validate_numeric(value: Any, field: str, rule_number: int) -> None:
    values = value if isinstance(value, list) else [value]
    if not values:
        raise FilteringUtilityError(
            f"Filter rule {rule_number} field '{field}' must not be empty."
        )
    try:
        for item in values:
            float(item)
    except (TypeError, ValueError) as exc:
        raise FilteringUtilityError(
            f"Filter rule {rule_number} field '{field}' must contain numeric value(s)."
        ) from exc


def _validate_rule(rule: Any, rule_number: int) -> None:
    """Validate one filtering rule before it reaches core.process_products."""
    if not isinstance(rule, dict):
        raise FilteringUtilityError(f"Filter rule {rule_number} must be an object.")

    _require_nonempty_string(rule, "target_var", rule_number)
    _require_nonempty_string(rule, "criteria_var", rule_number)
    operator = _require_nonempty_string(rule, "operator", rule_number)
    level = _require_nonempty_string(rule, "level", rule_number)

    if operator not in SUPPORTED_OPERATORS:
        raise FilteringUtilityError(
            f"Filter rule {rule_number} has unsupported operator '{operator}'."
        )

    # core.process_products compares normalized numeric levels such as "2" and "3".
    if level != "all" and not re.fullmatch(r"\d+", level):
        raise FilteringUtilityError(
            f"Filter rule {rule_number} has invalid level '{level}'. "
            "Use 'all' or a numeric processing level such as '2' or '3'."
        )

    present_and_fields = AND_FIELDS.intersection(rule)

    if operator in ARITHMETIC_OPERATORS:
        if "threshold" in rule or "target_value" in rule:
            raise FilteringUtilityError(
                f"Filter rule {rule_number} uses arithmetic operator '{operator}' and "
                "must not define 'threshold' or 'target_value'."
            )
        if present_and_fields:
            raise FilteringUtilityError(
                f"Filter rule {rule_number} uses arithmetic operator '{operator}' and "
                f"must not define {sorted(AND_FIELDS)}."
            )
        return

    if "threshold" not in rule:
        raise FilteringUtilityError(
            f"Filter rule {rule_number} must contain 'threshold' for operator '{operator}'."
        )
    if "target_value" not in rule:
        raise FilteringUtilityError(
            f"Filter rule {rule_number} must contain 'target_value' for operator '{operator}'."
        )

    if operator == "in":
        if not isinstance(rule["threshold"], list) or not rule["threshold"]:
            raise FilteringUtilityError(
                f"Filter rule {rule_number} operator 'in' requires a non-empty threshold list."
            )
    _validate_numeric(rule["threshold"], "threshold", rule_number)

    target_value = rule["target_value"]
    if not (isinstance(target_value, str) and target_value.lower() == "nan"):
        _validate_numeric(target_value, "target_value", rule_number)

    if present_and_fields and present_and_fields != AND_FIELDS:
        missing = sorted(AND_FIELDS - present_and_fields)
        raise FilteringUtilityError(
            f"Filter rule {rule_number} has an incomplete AND condition; missing: "
            + ", ".join(missing)
        )
    if present_and_fields == AND_FIELDS:
        _require_nonempty_string(rule, "criteria_var_AND", rule_number)
        and_operator = _require_nonempty_string(rule, "operator_AND", rule_number)
        if and_operator not in COMPARISON_OPERATORS:
            raise FilteringUtilityError(
                f"Filter rule {rule_number} has unsupported operator_AND '{and_operator}'."
            )
        if and_operator == "in":
            if not isinstance(rule["threshold_AND"], list) or not rule["threshold_AND"]:
                raise FilteringUtilityError(
                    f"Filter rule {rule_number} operator_AND 'in' requires a non-empty "
                    "threshold_AND list."
                )
        _validate_numeric(rule["threshold_AND"], "threshold_AND", rule_number)


def validate_filtering_config(config: dict[str, Any]) -> None:
    """Validate metadata, filter structure, and every external filtering rule."""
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

    pixel_filter = filters.get("pixel_filter")
    if not isinstance(pixel_filter, list):
        raise FilteringUtilityError(
            "External filtering configuration filters.pixel_filter must be a list."
        )
    for rule_number, rule in enumerate(pixel_filter, start=1):
        _validate_rule(rule, rule_number)

    variable_exclusion = filters.get("variable_exclusion", {})
    if not isinstance(variable_exclusion, dict):
        raise FilteringUtilityError(
            "External filtering configuration filters.variable_exclusion must be an object."
        )
    excluded_variables = variable_exclusion.get("excluded_variables", [])
    if not isinstance(excluded_variables, list) or not all(
        isinstance(item, str) for item in excluded_variables
    ):
        raise FilteringUtilityError(
            "External filtering configuration "
            "filters.variable_exclusion.excluded_variables must be a list of strings."
        )


def load_filtering_config(
    url: str,
    timeout: int = 30,
    max_attempts: int = 3,
    base_delay: float = 1.0,
) -> dict[str, Any]:
    """Download, parse, and validate a filtering configuration JSON document.

    Transient network failures are retried with exponential backoff and jitter.
    """
    if not isinstance(url, str) or not url.strip():
        raise FilteringUtilityError("Filtering configuration URL must be a non-empty string.")
    if max_attempts < 1:
        raise FilteringUtilityError("max_attempts must be at least 1.")

    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "harmony-filtering-service",
        },
    )

    payload: bytes | None = None
    last_error: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            with urlopen(request, timeout=timeout) as response:  # noqa: S310 - URL is curated metadata
                payload = response.read()
            break
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            last_error = exc
            if attempt == max_attempts:
                break
            delay = base_delay * (2 ** (attempt - 1)) + random.uniform(0, base_delay)
            time.sleep(delay)

    if payload is None:
        raise FilteringUtilityError(
            f"Unable to retrieve filtering configuration from '{url}' after "
            f"{max_attempts} attempt(s): {last_error}"
        ) from last_error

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
    """Extract a numeric L-level generically from a collection short name."""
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

    ``load_filtering_config`` validates external configuration before this helper is
    called. Mission and product are authoritative in the external filtering config.
    Runtime level/version come from Harmony collection metadata when available.
    TEMPO filename parsing in ``core.process_products`` remains unchanged and may
    replace these runtime values for TEMPO granules.
    """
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
    """Adapt a validated external config to the structure expected by process_products.

    Product identity is read from ``metadata.product`` in the external JSON; no
    collection/product name is hardcoded in service source code.
    """
    product_type = str(config["metadata"]["product"]).strip()
    return {product_type: {"filters": config["filters"]}}
