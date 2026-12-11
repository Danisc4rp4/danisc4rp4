# Changelog

All notable changes to the **danisc4rp4** Cloud-Native Platform & **Monetise** Multi-Asset Auto-Pilot are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.0.1] - 2026-12-11

### Changed
- **Unified Open Lots View (No More Artificial "Parked Pool")**: Removed the artificial `-1% / -2%` parked-pool split and the red "Recalculation Threshold" bars across Stocks, US Stocks, Commodities, ETFs, Crypto, and Wise FX.
- **Distance-from-Zero Indicator**: All open independent lots are now displayed together sorted from closest-to-sale (`🚀 TRAILING ATTIVO` / highest profit) down to underwater lots showing their exact distance below entry (`📉 -X.XX% da 0%`) until they recover to `0%` and reach their Trailing Take-Profit target.
- **Cleaner Slot Limits**: Unified per-section lot caps (`5` EU Stocks, `3` US Stocks, `3` Commodities, `3` EUR ETFs, `5` Crypto, `3` Wise FX) governed directly by available cash and the `max 2 lots/asset` grid rule.

## [2.0.0] - 2026-12-11

### Added
- **Multi-Lot Independent Grid (`monetise_lots`)**: Tracks each purchase as an independent lot in PostgreSQL (`venue`, `category`, `symbol`, `qty`, `entry_price_eur`, `cost_eur`, `peak_net_eur`). When a parked asset drops significantly (`>= 2.0%` on Trading 212, `>= 4.0%` on Kraken) and turns green in rebound, Monetise opens an independent lower Lot #2 (max 2 lots/asset) and sells only Lot #2 in profit while Lot #1 remains parked waiting for its original target. Near the same entry price, existing lots are reused without double-buying.
- **6 Live Multi-Asset Sections**: Added **US Stocks (15:30–22:00 CET)**, **Commodities (EUR ETCs)**, and **EUR ETFs** alongside **EU Stocks (35+ blue-chips)**, **Kraken Pro Crypto (290+ EUR pairs, 3 active slots)**, and **Wise FX**.
- **Shared Calculation Core (`quant_core.py`)**: Centralized `evaluate_trailing_take_profit` (`0.50%` pullback with `>= +€0.01` guaranteed net floor), `is_rebound_ready` (anti-falling-knife green rebound guard), `can_open_additional_lot`, `compute_entry_score`, and `compute_rolling_drawdown_bar`.
- **Kraken Pro Post-Only Maker LIMIT Orders**: Reduced crypto trading fees from `0.80%` taker to `0.25%` maker with automatic stale-order cancellation (`>4m`).
- **Zero-Downtime RollingUpdate & PostgreSQL Leader Election**: Replaced `Recreate` with `RollingUpdate (maxSurge: 1, maxUnavailable: 0)` + `preStop` drain + `pg_try_advisory_lock(884422)` single-writer leader election so deployments incur zero `503` downtime without risking duplicate orders.
- **GitHub Actions CI/CD & `pytest` Suite**: Added `.github/workflows/ci-images.yaml` to run `quant_core` unit tests and build/push `linux/arm64` images (`monetise`, `portfolio-api`, `portfolio-web`) to GHCR with immutable `sha-` tags.
- **Nightly PostgreSQL Backup CronJob**: Added `apps/base/postgres-backup.yaml` (`0 3 * * *` UTC, compressed `.sql.gz`, 14-day retention) reconciled via Flux CD.
- **Grafana Monetise P&L Waves Dashboard**: Added `danisc4rp4-monetise` with real-time per-position P&L wave (`monetise_position_pnl_eur`) and Trailing Take-Profit peak (`monetise_position_peak_pnl_eur`) panels.
- **Tax CSV Export & Trailing TP Audit Column**: Added `/api/monetise/export/tax-csv` (protected by `ADMIN_TOKEN`) and peak-to-reversal verification (`Picco €... → -X.XX%`) on every closed sale in the Earnings ledger.
- **Full 7-Language Portfolio CV & Monetise i18n**: Translated all Portfolio CV content (profile, experiences, projects, skills, certifications) and Monetise tabs into `EN`, `IT`, `ES`, `FR`, `DE`, `PL`, `NO` with automatic Cloudflare `cf-ipcountry` detection.

### Fixed
- **Trading 212 Fractional Sell Precision**: Preserved exact broker share quantity on full-position sells to prevent sub-€1.00 dust rejections (`min-opened-position-exceeded`).
- **Yahoo Finance Daily Change Calculation**: Used yesterday's actual daily close instead of 3-month `chartPreviousClose`.
- **Earnings Dashboard Reconciliation**: Split Trading 212 realized gains and cycle counts cleanly across EU Stocks, US Stocks, Commodities, and ETFs so section totals always match the global sum.
- **Mobile Tab Bar UX**: Enabled smooth horizontal touch scrolling with snap centering on mobile screens.
