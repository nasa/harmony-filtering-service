"""Tests for external filtering configuration utilities."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest import mock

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
            "pixel_filter": [{"target_var": "analysed_sst"}],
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
