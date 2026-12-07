# lending-risk-check

Recheck made-up Aave-style and Comet-style lending risk numbers from local JSON.

[![Checks](https://github.com/bde-labs/lending-risk-check/actions/workflows/checks.yml/badge.svg)](https://github.com/bde-labs/lending-risk-check/actions/workflows/checks.yml) ![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue) ![Zero Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen) ![MIT License](https://img.shields.io/badge/license-MIT-green)

## Quickstart

Run directly with `uvx` or install with `pipx` (Python 3.9+, zero dependencies):

```sh
# Run without installing. Pass a file on your machine.
uvx --from git+https://github.com/bde-labs/lending-risk-check lending-risk-check path/to/market.json

# Or install as a CLI command, then pass a local file
pipx install git+https://github.com/bde-labs/lending-risk-check
lending-risk-check path/to/market.json

# Or clone the repository and run the module
git clone https://github.com/bde-labs/lending-risk-check.git && cd lending-risk-check
python3 -B -m lending_risk_check samples/valid.json
```

A clean run of `samples/valid.json` ends with:

```
samples/valid.json:reserve:asset-c param-guards info: lt x bonus is 1.000020 exact but 10000 rounded half up, which passes the on-chain check
samples/valid.json:comet-asset:asset-b param-guards warning: liquidation_factor 0.700000 is below liquidate_cf 0.750000; the shortfall at the liquidation line is absorbed by reserves
samples/valid.json:comet-market:util-90 rate-curve warning: borrow rate x U is 0.061200, below the supply rate 0.066000; reserves shrink
samples/valid.json:comet-market:util-40 rate-curve warning: borrow rate x U is 0.011600, below the supply rate 0.013000; reserves shrink
files: 1, errors: 0, warnings: 3, infos: 1
```

An engineering demo on made-up data. It is not financial advice. No protocol, token or market is recommended. It checks arithmetic on made-up inputs only: no chain calls, no live parameters, no addresses.

`lending-risk-check` reads made-up configurations and positions shaped like an Aave v3 market and a Compound III (Comet) market and rechecks the risk numbers a bot, dashboard or config review says it computed. The rules are restated from public documentation in original code. No protocol source code is copied, vendored or translated.

## Use

```
python3 -B -m lending_risk_check [--json] FILE...
```

Each file is one JSON object with optional `constants`, `aave`, `comet` and `tolerance` (default 0.000001, absolute). Numbers may be JSON numbers or decimal strings and are read as exact decimals; basis-point fields are whole numbers up to 65535. Constants default to `close_factor` 0.5, `hf_threshold` 0.95, `min_base_max_close` 2000 and `min_leftover` 1000, and can be overridden.

Exit 1 if any finding is an `error`, else 0, and 2 for invalid input (one `error:` line on stderr).

## Checks

- `param-guards`: Aave `ltv_bps` must not be above `lt_bps`; when `lt_bps` is above 0 the bonus must be above 10000 and `(lt x bonus + 5000) // 10000` must not be above 10000, which is half-up on-chain rounding (an exact product just above 1 can pass, and is reported as `info`); when `lt_bps` is 0 the bonus must be 0. eMode categories also need non-zero `ltv_bps` and `lt_bps`. Rate parameters need `optimal_bps` from 100 to 9900, `slope1_bps` not above `slope2_bps` and a base plus both slopes of at most 100000. Comet needs `borrow_cf` below `liquidate_cf` (also after truncation to 4 decimals), `liquidate_cf` at most 1 and `store_front_price_factor` at most 1, and warns when `liquidation_factor` is below `liquidate_cf`.
- `health-factor`: the sum of value times liquidation threshold over the sum of debt, with the eMode threshold used only for reserves listed in the category; no debt gives `inf`.
- `liquidation`: the largest repayable debt, the seized collateral (capped at the balance), the protocol fee, the liquidator share, and the dust rule.
- `rate-curve`: the two-slope kink curve for both styles, the Aave supply rate derived from the borrow rate, and a warning when a Comet-style config pays suppliers more than borrowers pay.

## Limits

Not modeled: oracles, isolation mode and debt ceilings, siloed borrowing, deficits, interest accrual over time, APY compounding, Comet `buyCollateral` and governance. Live parameter values are deliberately not used.

## Contributing

Bug reports and sanitized fixtures are welcome. Open an [issue](https://github.com/bde-labs/lending-risk-check/issues) or start a [discussion](https://github.com/bde-labs/lending-risk-check/discussions). Run `bash check` from the repository root to verify all tests offline.
