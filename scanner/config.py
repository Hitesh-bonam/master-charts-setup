"""Paths and config loading shared by every scanner module."""
from __future__ import annotations

import logging
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DOCS = ROOT / "docs"
TEMPLATES = ROOT / "templates"

PRICES_FILE = DATA / "prices.parquet"
META_FILE = DATA / "meta.json"
SYMBOLS_FILE = DATA / "symbols.csv"
HOLIDAYS_FILE = DATA / "nse_holidays.csv"
HISTORY_DIR = DATA / "history"
INDEX_MEMBERS_FILE = DATA / "index_members.json"
ATH_FILE = DATA / "ath_before_start.json"
FAILED_FILE = DATA / "failed_symbols.txt"

# NSE indices Yahoo carries with full history (ticker -> display name).
INDICES = {
    "^NSEI": "Nifty 50",
    "^NSMIDCP": "Nifty Next 50",
    "^CNX100": "Nifty 100",
    "^CNX200": "Nifty 200",
    "^CRSLDX": "Nifty 500",
    "^NSEMDCP50": "Nifty Midcap 50",
    "NIFTYMIDCAP150.NS": "Nifty Midcap 150",
    "NIFTYSMLCAP250.NS": "Nifty Smallcap 250",
    "NIFTY_MICROCAP250.NS": "Nifty Microcap 250",
    "^BSESN": "BSE Sensex",
    "^INDIAVIX": "India VIX",
    "^NSEBANK": "Nifty Bank",
    "^CNXPSUBANK": "Nifty PSU Bank",
    "NIFTY_FIN_SERVICE.NS": "Nifty Financial Services",
    "^CNXIT": "Nifty IT",
    "^CNXPHARMA": "Nifty Pharma",
    "^CNXAUTO": "Nifty Auto",
    "^CNXFMCG": "Nifty FMCG",
    "^CNXMETAL": "Nifty Metal",
    "^CNXREALTY": "Nifty Realty",
    "^CNXENERGY": "Nifty Energy",
    "^CNXINFRA": "Nifty Infrastructure",
    "^CNXPSE": "Nifty PSE",
    "^CNXMNC": "Nifty MNC",
    "^CNXCONSUM": "Nifty Consumption",
}


def load_config(path: str | os.PathLike | None = None) -> dict:
    p = Path(path) if path else ROOT / "config.yaml"
    with open(p, "r", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    return cfg


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    for noisy in ("yfinance", "urllib3", "peewee", "matplotlib"):
        logging.getLogger(noisy).setLevel(logging.CRITICAL)
    return logging.getLogger("scanner")
