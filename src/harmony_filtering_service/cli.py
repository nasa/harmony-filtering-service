"""Command-line interface for running the filtering engine with an external config."""

import argparse
import os

from harmony_filtering_service import core
from harmony_filtering_service.config_utility import (
    load_filtering_config,
    metadata_from_filtering_config,
    prepare_filtering_config,
)
from harmony_filtering_service.config_validator import load_and_validate_config
from harmony_filtering_service.exceptions import FilteringUtilityError


def main() -> None:
    """Load settings and an external filtering configuration, then process a granule."""
    parser = argparse.ArgumentParser(description="Filtering Utility CLI")
    parser.add_argument(
        "--settings",
        default="config/settings.json",
        help="Path to settings.json file",
    )
    parser.add_argument(
        "--settings-schema",
        default="config/settings_schema.json",
        help="Path to settings schema file",
    )
    parser.add_argument(
        "--config-url",
        required=True,
        help="Public URL of the external filtering configuration JSON",
    )
    parser.add_argument(
        "--short-name",
        required=True,
        help="Collection short name (used generically for runtime level metadata)",
    )
    parser.add_argument("--version", default=None, help="Collection version ID")
    parser.add_argument("--filename", required=True, help="Granule filename in data_dir")
    parser.add_argument("--variable", required=True, help="Requested variable/full path")

    args = parser.parse_args()

    if not os.path.exists(args.settings):
        raise FileNotFoundError(f"Settings file '{args.settings}' not found.")
    if not os.path.exists(args.settings_schema):
        raise FileNotFoundError(f"Schema file '{args.settings_schema}' not found.")

    try:
        settings = load_and_validate_config(args.settings, args.settings_schema)
        external_config = load_filtering_config(args.config_url)
        metadata = metadata_from_filtering_config(
            external_config,
            args.short_name,
            args.version,
        )
        config = prepare_filtering_config(external_config)
        core.process_products(
            settings,
            config,
            metadata,
            args.filename,
            args.variable,
        )
    except FilteringUtilityError as exc:
        print(f"Filtering error: {exc}")


if __name__ == "__main__":
    main()
