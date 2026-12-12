"""Flat YAML/JSON configuration loader and CLI entrypoint for MockX."""

from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import sys
from typing import Any, Dict

import yaml

from .main import MockExchange


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logging.getLogger("quickfix").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


def load_config(config_path: str) -> Dict[str, Any]:
    """Load flat YAML or JSON config and apply QUESTDB_* environment overrides."""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"Configuration file not found: {config_path}")

    raw = path.read_text(encoding="utf-8")
    config = json.loads(raw) if path.suffix.lower() == ".json" else yaml.safe_load(raw)
    if not isinstance(config, dict):
        raise ValueError("Configuration root must be a mapping")

    if "exchange_name" not in config:
        raise ValueError("Missing required field: exchange_name")
    if not config.get("instruments") and not config.get("symbols"):
        raise ValueError("Configuration must define 'instruments' or 'symbols'")

    config.setdefault("latency", {"network_ms": 0, "engine_ms": 1})
    config.setdefault("execution", {"partial_fill_prob": 0.0, "reject_prob": 0.0, "random_seed": 42})
    config.setdefault("scheduler", {"mode": "external", "rate": 1.0, "interval_ms": 10})
    config.setdefault("admin_api", {"host": "0.0.0.0", "port": 8000})

    qdb = dict(config.get("questdb") or {})
    if "QUESTDB_ENABLED" in os.environ:
        qdb["enabled"] = os.environ["QUESTDB_ENABLED"].strip().lower() in {"1", "true", "yes"}
    if "QUESTDB_URL" in os.environ:
        qdb["url"] = os.environ["QUESTDB_URL"].strip()
    if "QUESTDB_USERNAME" in os.environ:
        qdb["username"] = os.environ["QUESTDB_USERNAME"].strip() or None
    if "QUESTDB_PASSWORD" in os.environ:
        qdb["password"] = os.environ["QUESTDB_PASSWORD"].strip() or None
    if qdb:
        config["questdb"] = qdb

    return config


def main() -> None:
    parser = argparse.ArgumentParser(description="MockX - Deterministic mock exchange simulator")
    parser.add_argument(
        "--config",
        type=str,
        default=os.environ.get("CFG_PATH", "/etc/mockx/mockx.yml"),
        help="Path to YAML or JSON exchange configuration file",
    )
    parser.add_argument(
        "--fix-config",
        type=str,
        default=os.environ.get("FIX_CONFIG_FILE"),
        help="Path to QuickFIX acceptor .cfg file",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default=os.environ.get("LOG_LEVEL", "INFO"),
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity",
    )
    args = parser.parse_args()

    setup_logging(args.log_level)
    logger = logging.getLogger(__name__)
    try:
        config = load_config(args.config)
        exchange = MockExchange(config, fix_cfg=args.fix_config)
        exchange.run()
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception as exc:
        logger.error("Failed to start MockX: %s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
