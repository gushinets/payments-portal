"""Monthly timestamp boundaries for synthetic paid-access scenarios."""

from calendar import monthrange
from datetime import datetime


def monthly_boundaries(boundary: datetime) -> tuple[datetime, datetime, datetime]:
    """Return the instance anchor and adjacent boundaries around a known deadline."""

    def shift(delta: int) -> datetime:
        year, month_zero = divmod(boundary.year * 12 + boundary.month - 1 + delta, 12)
        month = month_zero + 1
        return boundary.replace(year=year, month=month, day=min(boundary.day, monthrange(year, month)[1]))

    previous = shift(-1)
    # A clipped date cannot anchor the return to a longer month. Every
    # short month is preceded by a month with 31 days.
    anchor = previous if previous.day == boundary.day else shift(-2)
    return anchor, previous, shift(1)
