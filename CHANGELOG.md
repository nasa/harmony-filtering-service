## v0.5.0 - 2026-12-03
- Externalized filtering configuration retrieval through UMM-Var RelatedURL.
- Removed runtime dependency on internal filtering config files.
- Added validation for external filtering metadata and individual filter rules so malformed rules fail early with readable errors.
- Added retry with exponential backoff and jitter for transient failures while retrieving external filtering configuration.
- Documented that production filtering configuration URLs should use a durable NASA-managed location.

## v0.4.0 - 2026-10-20
- Added `add`, `subtract`, `multiply` and `divide` filter rule operators, which combine the target variable with the criteria variable pixel by pixel. This supports corrections such as the SWOT L2 LR SSH crossover correction (`ssh_karin + height_cor_xover`). Rules using these operators do not need `threshold` or `target_value`.
- Added support for PODAAC's SWOT L2 KaRIn Low Rate SSH collections (`SWOT_L2_LR_SSH_<subcollection>_<version>`).

## v0.3.2 - 2026-07-01
- Preserved the original input filename for unrecognized/undefined collections when filtering is skipped.

## v0.3.1 - 2026-06-08
- Reverted a regression introduced in v0.3.0 where jobs that produce no output would throw an error.

## v0.3.0 - 2026-05-13
- Added support for PODAAC's GAMSSA, AVHRRF STAR, AVHRR OI NCEI, and MODIS L3 SST datasets
- Refactored code for determining dataset-level metadata to use collection short name

## v0.2.0 - 2026-04-14
- Added support for PODAAC GHRSST MUR and MUR25 collections
- Added support for filter rules with "and" logical operators
- Various fixes and updates for unit tests

## v0.1.1 - 2026-03-09

## v0.1.0 — 2025-04-28
- Initial release
- Added Harmony‐service repo scaffold:
  - `docker/` with service & test Dockerfiles
  - `bin/` with `build-image` script
  - `harmony_filtering_service/adapter.py` and others
  - Stub `tests/` and GitHub Actions workflow
- Included README, CONTRIBUTING, and LICENSE placeholders
