import re
from datetime import date, datetime
from dateutil import parser as dateutil_parser

def compute_age(dob_str: str) -> int:
    """Return the current age in whole years for a given YYYY-MM-DD string."""
    dob = datetime.strptime(dob_str, "%Y-%m-%d").date()
    today = date.today()
    age = today.year - dob.year
    if (today.month, today.day) < (dob.month, dob.day):
        age -= 1
    return age

def parse_dob(raw_date: str) -> str | None:
    """
    Attempt to parse a raw date string into 'YYYY-MM-DD'.
    Returns None if parsing fails or the date is implausible (future or >120 years).
    """
    try:
        # Detect if year is first (e.g., 2000-01-01) vs day first
        year_first = bool(re.match(r'^\d{4}', raw_date))
        parsed: datetime = dateutil_parser.parse(
            raw_date,
            dayfirst=not year_first,
            yearfirst=year_first,
        )
        
        today = date.today()
        # Rule 1: Cannot be in the future
        if parsed.date() >= today:
            return None
        # Rule 2: Cannot be more than 120 years old
        if today.year - parsed.year > 120:
            return None
            
        return parsed.strftime("%Y-%m-%d")
    except (ValueError, OverflowError, TypeError):
        return None
