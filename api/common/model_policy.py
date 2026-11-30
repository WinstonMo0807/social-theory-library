"""Model identities which the library has retired from generation."""
import re

_FOUR_BILLION = re.compile(r"(?<![\d.])4(?:\.0+)?b(?![a-z0-9])", re.IGNORECASE)


def retired_generation_model(*identities):
    return any(_FOUR_BILLION.search(str(value)) for value in identities if value)
