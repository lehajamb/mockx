"""Read exchange configuration and seed files without rounding decimal inputs."""

import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml


class _ConfigLoader(yaml.SafeLoader):
    """Keep normal YAML types, including booleans, but read decimals exactly."""


def _read_decimal(loader: yaml.SafeLoader, node: yaml.ScalarNode) -> Decimal | float:
    try:
        return Decimal(loader.construct_scalar(node))
    except InvalidOperation:
        # YAML also recognizes non-decimal floats such as .inf and .nan.
        return loader.construct_yaml_float(node)


_ConfigLoader.add_constructor("tag:yaml.org,2002:float", _read_decimal)


class _SeedLoader(_ConfigLoader):
    # Resolve merge keys but keep untagged seed scalars verbatim (e.g. ClOrdID 001).
    yaml_implicit_resolvers = {"<": yaml.SafeLoader.yaml_implicit_resolvers["<"]}


# SafeLoader flattens merge keys first, so a remaining << scalar is a literal value.
_SeedLoader.add_constructor("tag:yaml.org,2002:merge", _SeedLoader.construct_yaml_str)


def load_data_file(path: Path, *, seed: bool = False) -> Any:
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        return json.loads(raw, parse_float=str if seed else Decimal)
    return yaml.load(raw, Loader=_SeedLoader if seed else _ConfigLoader)
