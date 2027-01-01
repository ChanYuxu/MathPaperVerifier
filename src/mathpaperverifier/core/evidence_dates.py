"""Validate bibliographic dates at the precision established by the source."""

from datetime import date
import re

from .contracts import ContractError, require


DAY_PATTERN = "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
PUBLICATION_PATTERN = "^[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?$"


def validate_evidence_date(value, *, publication=False):
    pattern = PUBLICATION_PATTERN if publication else DAY_PATTERN
    message = ("Use the publication date at the recorded precision (YYYY, YYYY-MM, or YYYY-MM-DD)."
               if publication else "Use an actual search date in YYYY-MM-DD format.")
    require(re.fullmatch(pattern, value), message)
    parts = [int(part) for part in value.split("-")]
    # Use the first possible day solely to check the calendar, without
    # assigning that day to the historical event or changing its evidence.
    try:
        date(*(parts + [1] * (3 - len(parts))))
    except ValueError as error:
        raise ContractError(message) from error
