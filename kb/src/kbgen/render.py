"""Locale-aware rendering of a sheet value (``2%``, ``USD 5.000``, ``1-2 días hábiles``)."""
from kbgen.sheet import Fact

_UNITS = {
    "bdays": {"es": ("día hábil", "días hábiles"), "en": ("business day", "business days")},
    "hours": {"es": ("hora", "horas"), "en": ("hour", "hours")},
    "months": {"es": ("mes", "meses"), "en": ("month", "months")},
}


def _number(value: int | float, locale: str) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = f"{value:,}" if isinstance(value, int) else f"{value:g}"
    if locale == "es":
        return text.replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    return text


def figure(fact: Fact, locale: str) -> str:
    value = fact.value
    if isinstance(value, str) and fact.unit in ("pct", "usd", "count"):
        return value
    shown = value if isinstance(value, str) else _number(value, locale)
    match fact.unit:
        case "pct":
            return f"{shown}%"
        case "usd":
            return f"USD {shown}"
        case "count":
            return str(shown)
        case unit:
            singular, plural = _UNITS[unit][locale]
            return f"{shown} {singular if value == 1 else plural}"
