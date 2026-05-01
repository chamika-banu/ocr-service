# DoB Extraction Constants and Patterns

# Covers the most common date formats found on government IDs:
#   12/04/1989   12-04-1989   12.04.1989
#   1989/04/12   1989-04-12
#   12 April 1989   12 Apr 1989
DOB_PATTERNS = [
    r'\b(\d{2}[\/\-\.]\d{2}[\/\-\.]\d{4})\b',
    r'\b(\d{4}[\/\-\.]\d{2}[\/\-\.]\d{2})\b',
    r'\b(\d{1,2}\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|'
    r'Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)'
    r'\s+\d{4})\b',
]

# Anchor keywords indicating a date is likely a DoB (not expiry/issue).
DOB_CONTEXT_KEYWORDS = [
    'birth', 'dob', 'd.o.b', 'born', 'date of birth', 'උපන් දිනය',
]

# Escalation Thresholds

# These constants control when Tier 1 (PaddleOCR + regex) escalates to
# Tier 2 (Florence-2-large-ft). Tune these based on real-world accuracy data.

# If the raw OCR text is shorter than this, the image is likely too blurry,
# cropped, or low-resolution to trust Tier 1. Escalate to Florence-2.
ESCALATION_MIN_TEXT_LENGTH = 20

# If Tier 1 finds more than this many unanchored date candidates (i.e., dates
# NOT preceded by a DoB keyword in the 60-char context window), the result is
# ambiguous. Escalate to Florence-2 to resolve.
ESCALATION_MAX_UNANCHORED_CANDIDATES = 1
