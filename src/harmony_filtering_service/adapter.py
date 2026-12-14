# src/harmony_filtering_service/adapter.py
import argparse
import re
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import harmony_service_lib
import xarray as xr
from harmony_service_lib.util import download, stage
from pystac import Asset, Item

from harmony_filtering_service.adapter_utils import (
    load_and_prepare_settings,
)  # see below
from harmony_filtering_service.core import process_products
from harmony_filtering_service.config_utility import (
    find_filtering_config_url,
    get_variable_name,
    load_filtering_config,
    metadata_from_filtering_config,
    prepare_filtering_config,
)
from harmony_filtering_service.exceptions import FilteringUtilityError

# ensure ENV=dev if nothing else
# os.environ.setdefault("ENV", "dev")

# In adapter.py, update your flatten_product_group to also drop the unwanted vars:


def flatten_product_group(src: Path) -> Path:
    """
    Read src, pull all vars from the 'product' group up into the root,
    drop weight + the specified product‐group vars, write to a new
    '_flattened' file, and return that path.
    """
    ds0 = xr.open_dataset(src)

    # 1) merge product group if present
    try:
        with xr.open_dataset(src, group="product") as ds_prod:
            ds0.update(ds_prod)
    except OSError:
        # no 'product' group → nothing to flatten or drop in it
        pass

    # 2) drop unwanted variables if they exist
    vars_to_drop = [
        "weight",
        "vertical_column_troposphere",
        "vertical_column_troposphere_uncertainty",
        "main_data_quality_flag",
    ]
    present = [v for v in vars_to_drop if v in ds0]
    if present:
        ds0 = ds0.drop_vars(present)

    # 3) write out flattened+pruned file
    out = src.with_name(src.stem + "_flattened.nc")
    ds0.to_netcdf(out, mode="w")
    return out


def convert_time_and_stage(src: Path) -> str:
    """
    Read src with decode_times=False, apply decode_cf(use_cftime),
    write to /tmp/<basename>_cf.nc, and return the path to stage.
    """
    # 1) Open without decoding
    ds = xr.open_dataset(src, decode_times=False)
    # 2) Apply CF decoder with cftime
    ds_cf = xr.decode_cf(ds, use_cftime=True)

    # 3) Write out to a temp file under /tmp (owned by dockeruser)
    tmp = Path("/tmp") / (src.stem + "_cf.nc")
    ds_cf.to_netcdf(tmp, mode="w")

    return str(tmp)


class FilteringAdapter(harmony_service_lib.BaseHarmonyAdapter):  # type: ignore[misc]
    def process_item(self, item: Item, source: Any) -> Item:
        result = item.clone()
        result.assets = {}

        # 0) Determine variables that need processing
        variable_objects = list(source.process("variables") or [])

        if not variable_objects:
            raise FilteringUtilityError(
                "A requested UMM-Var is required because filtering configuration "
                "is loaded from the variable's FILTERING CONFIGURATION RelatedURL."
            )

        variable_names = [get_variable_name(var) for var in variable_objects]
        self.logger.info("Processing variables %s", variable_names)

        # The current filtering engine processes one requested variable per invocation.
        # Preserve that behavior while obtaining the configuration from the same
        # UMM-Var metadata record.
        selected_variable = variable_objects[0]
        myvariable = get_variable_name(selected_variable)
        self.logger.info("First variable is %s", myvariable)

        filtering_config_url = find_filtering_config_url(selected_variable)
        if filtering_config_url is not None:
            self.logger.info("Filtering configuration URL: %s", filtering_config_url)
            external_config = load_filtering_config(filtering_config_url)
        else:
            self.logger.info(
                "Variable '%s' has no FILTERING CONFIGURATION RelatedURL. "
                "Skipping filtering.",
                myvariable,
            )
            external_config = None

        # 1) Product identity comes from the external filtering configuration.
        # Runtime collection metadata is used only for generic level/version values.
        metadata = None
        if external_config is not None:
            metadata = metadata_from_filtering_config(
                external_config,
                source["shortName"],
                source["versionId"],
            )
            self.logger.info(
                "Instrument: %s, Product: %s",
                metadata["instrument"],
                metadata["product"],
            )

        # 2) Download into the data dir
        base = Path(__file__).parent.parent
        settings_path = base / "config" / "settings.json"
        settings = load_and_prepare_settings(settings_path)
        data_dir = Path(settings["data_dir"])
        data_dir.mkdir(parents=True, exist_ok=True)

        asset = next((v for v in item.assets.values() if "data" in (v.roles or [])), None)
        if asset is None:
            raise FilteringUtilityError("No data asset found in item")

        local_in = download(
            asset.href,
            data_dir,
            logger=self.logger,
            access_token=self.message.accessToken,
        )

        # Always recover the original filename from the asset href
        parsed = urlparse(asset.href)
        in_fname = Path(unquote(parsed.path)).name

        # Strip leading “digits_” if present
        clean_fname = re.sub(r"^\d+_", "", in_fname)
        self.logger.info("clean_fname: %s", clean_fname)

        # Rename the downloaded file in data_dir to the original/clean filename
        staged_input = data_dir / clean_fname
        shutil.move(local_in, staged_input)

        if external_config is not None:
            # 3) Use the filtering configuration curated on the requested UMM-Var.
            # Product identity and filtering rules both come from the external config.
            filtered_cfg = prepare_filtering_config(external_config)

            # 4) Run the filtering rules on the product
            try:
                process_products(
                    settings,
                    filtered_cfg,
                    metadata,
                    clean_fname,
                    myvariable,
                )
            except FilteringUtilityError as e:
                self.logger.error(str(e))
                raise

            # 5) find the one filtered file and stage it
            out_dir = Path(settings["output_dir"])
            base_stem = staged_input.stem
            filtered = out_dir / f"{base_stem}_filtered.nc"

            if not filtered.exists():
                emsg = f"^^^^: Expected filtered output but none found at {filtered}"
                self.logger.error(emsg)
                return

            final_file = filtered
        else:
            self.logger.info(
                "No filtering configuration curated for variable '%s'. "
                "Passing input through without filtering.",
                myvariable,
            )
            final_file = staged_input

        url = stage(
            final_file,
            final_file.name,
            "application/x-netcdf",
            location=self.message.stagingLocation,
            logger=self.logger,
        )

        # add it to the STAC
        result.assets["data"] = Asset(
            href=url,
            title=final_file.name,
            media_type="application/x-netcdf",
            roles=["data"],
        )

        return result


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="filtering", description="Run the filtering service"
    )
    harmony_service_lib.setup_cli(parser)
    args = parser.parse_args()
    if harmony_service_lib.is_harmony_cli(args):
        harmony_service_lib.run_cli(parser, args, FilteringAdapter)
    else:
        parser.error("Only --harmony CLIs are supported")


if __name__ == "__main__":
    main()
