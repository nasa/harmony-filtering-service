"""Tests for external filtering configuration utilities."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest import mock
from urllib.error import URLError

import pytest

from harmony_filtering_service.config_utility import (
    find_filtering_config_url,
    get_variable_name,
    load_filtering_config,
    metadata_from_filtering_config,
    prepare_filtering_config,
    validate_filtering_config,
)
from harmony_filtering_service.exceptions import FilteringUtilityError


CONFIG_URL = "https://example.test/MUR_Filtering.json"


def _external_config(product="MUR", mission="MUR"):
    return {
        "metadata": {
            "mission": mission,
            "product": product,
            "config_type": "filtering",
            "schema_version": "1.0",
        },
        "filters": {
            "pixel_filter": [
                {
                    "target_var": "analysed_sst",
                    "criteria_var": "mask",
                    "operator": "equal-to",
                    "threshold": "2",
                    "target_value": "nan",
                    "level": "all",
                }
            ],
            "variable_exclusion": {"excluded_variables": []},
        },
    }


def test_find_filtering_config_url_from_object_metadata():
    variable = SimpleNamespace(
        name="analysed_sst",
        relatedUrls=[
            SimpleNamespace(
                url="https://example.test/colormap.txt",
                type="Color Map",
                subtype="Harmony GDAL",
            ),
            SimpleNamespace(
                url=CONFIG_URL,
                type="SERVICE CONFIGURATION",
                subtype="FILTERING CONFIGURATION",
            ),
        ],
    )

    assert find_filtering_config_url(variable) == CONFIG_URL


def test_find_filtering_config_url_from_dict_metadata():
    variable = {
        "name": "analysed_sst",
        "relatedUrls": [
            {
                "url": CONFIG_URL,
                "type": "SERVICE CONFIGURATION",
                "subtype": "FILTERING CONFIGURATION",
            }
        ],
    }

    assert find_filtering_config_url(variable) == CONFIG_URL


def test_find_filtering_config_url_missing_returns_none():
    variable = SimpleNamespace(name="product/ozone_profile", relatedUrls=[])
    assert find_filtering_config_url(variable) is None


def test_find_filtering_config_url_none_url_raises_clear_error():
    variable = SimpleNamespace(
        name="product/ozone_profile",
        relatedUrls=[
            SimpleNamespace(
                url=None,
                type="SERVICE CONFIGURATION",
                subtype="FILTERING CONFIGURATION",
            )
        ],
    )

    with pytest.raises(FilteringUtilityError, match="entry without a URL"):
        find_filtering_config_url(variable)


def test_find_filtering_config_url_empty_url_raises_clear_error():
    variable = SimpleNamespace(
        name="product/ozone_profile",
        relatedUrls=[
            SimpleNamespace(
                url="",
                type="SERVICE CONFIGURATION",
                subtype="FILTERING CONFIGURATION",
            )
        ],
    )

    with pytest.raises(FilteringUtilityError, match="entry without a URL"):
        find_filtering_config_url(variable)


def test_load_filtering_config_downloads_and_validates_json():
    response = mock.MagicMock()
    response.__enter__.return_value.read.return_value = json.dumps(
        _external_config()
    ).encode("utf-8")

    with mock.patch("harmony_filtering_service.config_utility.urlopen", return_value=response):
        config = load_filtering_config(CONFIG_URL)

    assert config["metadata"]["product"] == "MUR"
    assert config["filters"]["pixel_filter"][0]["target_var"] == "analysed_sst"


def test_load_filtering_config_rejects_invalid_json():
    response = mock.MagicMock()
    response.__enter__.return_value.read.return_value = b"not-json"

    with mock.patch("harmony_filtering_service.config_utility.urlopen", return_value=response):
        with pytest.raises(FilteringUtilityError, match="not valid JSON"):
            load_filtering_config(CONFIG_URL)


def test_validate_filtering_config_requires_metadata_fields():
    config = _external_config()
    del config["metadata"]["product"]

    with pytest.raises(FilteringUtilityError, match="product"):
        validate_filtering_config(config)


def test_validate_filtering_config_requires_filtering_config_type():
    config = _external_config()
    config["metadata"]["config_type"] = "compositor"

    with pytest.raises(FilteringUtilityError, match="config_type"):
        validate_filtering_config(config)


def test_prepare_external_config_uses_product_from_metadata():
    external = _external_config(product="ANY_NEW_PRODUCT", mission="ANY_MISSION")
    prepared = prepare_filtering_config(external)

    assert list(prepared) == ["ANY_NEW_PRODUCT"]
    assert prepared["ANY_NEW_PRODUCT"]["filters"] == external["filters"]


def test_metadata_from_external_config_has_no_product_registry_dependency():
    external = _external_config(product="BRAND_NEW_PRODUCT", mission="NEW_MISSION")

    metadata = metadata_from_filtering_config(
        external,
        short_name="WHATEVER_BRAND_NEW_PRODUCT_L7_TEST",
        version_id="V99",
    )

    assert metadata == {
        "instrument": "NEW_MISSION",
        "product": "BRAND_NEW_PRODUCT",
        "level": "7",
        "version": "V99",
        "timestamp": "",
        "sequence": "",
    }


def test_metadata_level_extraction_supports_hyphenated_short_name():
    metadata = metadata_from_filtering_config(
        _external_config(),
        short_name="MUR-JPL-L4-GLOB-v4.1",
        version_id="v4.1",
    )
    assert metadata["level"] == "4"


def test_get_variable_name_supports_dict_metadata():
    assert get_variable_name({"name": "sst"}) == "sst"


@pytest.mark.parametrize("missing_field", ["target_var", "criteria_var", "operator", "level"])
def test_validate_filtering_config_requires_common_rule_fields(missing_field):
    config = _external_config()
    del config["filters"]["pixel_filter"][0][missing_field]

    with pytest.raises(FilteringUtilityError, match=missing_field):
        validate_filtering_config(config)


def test_validate_filtering_config_requires_comparison_threshold():
    config = _external_config()
    del config["filters"]["pixel_filter"][0]["threshold"]

    with pytest.raises(FilteringUtilityError, match="threshold"):
        validate_filtering_config(config)


def test_validate_filtering_config_requires_comparison_target_value():
    config = _external_config()
    del config["filters"]["pixel_filter"][0]["target_value"]

    with pytest.raises(FilteringUtilityError, match="target_value"):
        validate_filtering_config(config)


def test_validate_filtering_config_rejects_invalid_level():
    config = _external_config()
    config["filters"]["pixel_filter"][0]["level"] = "L2"

    with pytest.raises(FilteringUtilityError, match="invalid level"):
        validate_filtering_config(config)


def test_validate_filtering_config_accepts_arithmetic_rule_without_threshold():
    config = _external_config()
    config["filters"]["pixel_filter"] = [
        {
            "target_var": "ssh_karin",
            "criteria_var": "height_cor_xover",
            "operator": "add",
            "level": "all",
        }
    ]

    validate_filtering_config(config)


def test_validate_filtering_config_rejects_incomplete_and_condition():
    config = _external_config()
    rule = config["filters"]["pixel_filter"][0]
    rule["criteria_var_AND"] = "analysed_sst"

    with pytest.raises(FilteringUtilityError, match="incomplete AND condition"):
        validate_filtering_config(config)


def test_load_filtering_config_retries_transient_network_failure():
    response = mock.MagicMock()
    response.__enter__.return_value.read.return_value = json.dumps(
        _external_config()
    ).encode("utf-8")

    with (
        mock.patch(
            "harmony_filtering_service.config_utility.urlopen",
            side_effect=[URLError("temporary"), response],
        ) as mocked_urlopen,
        mock.patch("harmony_filtering_service.config_utility.time.sleep") as mocked_sleep,
        mock.patch("harmony_filtering_service.config_utility.random.uniform", return_value=0),
    ):
        config = load_filtering_config(CONFIG_URL, max_attempts=2, base_delay=0.01)

    assert config["metadata"]["product"] == "MUR"
    assert mocked_urlopen.call_count == 2
    mocked_sleep.assert_called_once_with(0.01)


def test_load_filtering_config_raises_after_retry_exhaustion():
    with (
        mock.patch(
            "harmony_filtering_service.config_utility.urlopen",
            side_effect=URLError("still unavailable"),
        ) as mocked_urlopen,
        mock.patch("harmony_filtering_service.config_utility.time.sleep"),
        mock.patch("harmony_filtering_service.config_utility.random.uniform", return_value=0),
    ):
        with pytest.raises(FilteringUtilityError, match="after 3 attempt"):
            load_filtering_config(CONFIG_URL, max_attempts=3, base_delay=0.01)

    assert mocked_urlopen.call_count == 3
