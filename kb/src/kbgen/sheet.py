"""Product sheet: the structured truth articles AND evaluation answers are generated from (PLAN.md §3.1)."""
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

Unit = Literal["pct", "usd", "bdays", "hours", "months", "count"]
ProductId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,19}$")]
FactId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,29}$")]


class SheetError(ValueError):
    """The product sheet is malformed."""


class Bilingual(BaseModel):
    model_config = ConfigDict(extra="forbid")
    es: str = Field(min_length=1)
    en: str = Field(min_length=1)


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Bilingual
    value: int | float | str
    unit: Unit


class Product(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Bilingual
    facts: dict[FactId, Fact]


class Sheet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company: str
    seed: int
    products: dict[ProductId, Product]


def parse_sheet(data: dict) -> Sheet:
    try:
        return Sheet.model_validate(data)
    except ValidationError as exc:
        raise SheetError(str(exc)) from exc


def load_sheet(path: str | Path) -> Sheet:
    return parse_sheet(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
