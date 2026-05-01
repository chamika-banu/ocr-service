# OCR Coordination Service — Implementation Guide

## Overview

This is a FastAPI microservice that orchestrates a **two-tier Date of Birth extraction pipeline** for government-issued ID documents. It is the primary entry point for the InrCliq indentity verification backend, sitting between the NestJS backend and the remote Florence-2 VLM service.

- **Tier 1 (local):** `PaddleOCR` (PP-OCRv5) + regex + spatial heuristics — handles ~70–90% of requests locally
- **Tier 2 (remote):** `Florence-2` (DocVQA) via HTTP — invoked only for complex/ambiguous cases
- **Port:** `8001`

---

## File Structure

```text
ocr-service/
├── main.py                     # App entry point, FastAPI lifespan, service instantiation
├── coordinator.py              # DoBCoordinator — tiered pipeline logic and escalation decisions
├── schemas.py                  # Pydantic request/response models (strict)
├── requirements.txt            # Python dependencies
├── Dockerfile                  # CPU image (python:3.11-slim)
├── docker-compose.yml          # Local dev
├── docker-compose.prod.yml     # Production overlay
├── Makefile                    # Build/serve shortcuts
├── routes/
│   ├── health.py               # GET /health — model status and Florence URL
│   ├── verify.py               # POST /verify/id — primary verification endpoint
│   └── debug.py                # POST /debug/compare — side-by-side Paddle vs Florence (dev only)
├── services/
│   ├── paddle_service.py       # PaddleOCR wrapper: OCR → regex → PaddleExtractionResult
│   └── constants.py            # Regex patterns, DoB keywords, escalation thresholds
├── handlers/
│   └── exceptions.py           # Global structured JSON error handlers
└── utils/
    ├── managed_file.py         # Async context manager: download → yield → delete
    ├── download.py             # httpx image downloader
    └── date_utils.py           # parse_dob(), compute_age()
```

---

## Full Request Lifecycle

### Step 1 — Request received at `POST /verify/id`

The route (`routes/verify.py`) receives an `IDVerificationRequest`:

```json
{
  "session_id": "uuid-1234",
  "id_image_url": "https://cdn.example.com/id-docs/abc-123.jpg"
}
```

Pydantic validates the payload: `extra="forbid"` rejects unknown fields, `HttpUrl` validates the URL. `session_id` is stored in `request.state` for downstream log correlation.

### Step 2 — Image download & Resolution Guard (`utils/managed_file.py`)

Inside `async with managed_temp_file(id_image_url)`:

1. `download_image()` fetches the image via `httpx` with a 15-second timeout into a `NamedTemporaryFile`.
2. **Resolution Guard:** If the image dimensions exceed `MAX_DIMENSION` (1024px), the service automatically downscales the image using `Pillow` (LANCZOS resampling). This prevents the CPU from hanging while processing high-resolution (12MP+) smartphone photos.
3. The local path (pointing to the resized image) is yielded into the route body.
4. On exit (whether success or exception), `os.unlink()` deletes the file, preventing ephemeral disk accumulation.

If the download or resizing fails, a `400 Bad Request` is returned before any OCR runs.

### Step 3 — Tier 1: PaddleOCR extraction (`services/paddle_service.py`)

`PaddleService` is instantiated once at startup (via `lifespan` in `main.py`) and stored in `app.state.service`. It is shared across all requests.

**Model loading:**

```python
PaddleOCR(lang='en', ocr_version='PP-OCRv5', use_textline_orientation=True)
```

`use_textline_orientation=True` handles rotated or tilted ID photos (replaces the deprecated `use_angle_cls`). PP-OCRv5 models (~150 MB) are downloaded on first startup and cached at `/root/.paddleocr`.

**`_run_ocr(image_path)`** runs PaddleOCR and normalises the result across three possible output formats (PP-OCRv5 `OCRResult` object, legacy v2 list format, and dict fallback) into a single flat list of text strings, joined with newlines.

**`_extract_candidates(text)`** runs a regex sweep over the joined OCR text using `DOB_PATTERNS` from `services/constants.py`:

```python
DOB_PATTERNS = [
    r'\b(\d{2}[\/\-\.]\d{2}[\/\-\.]\d{4})\b',   # 12/04/1989
    r'\b(\d{4}[\/\-\.]\d{2}[\/\-\.]\d{2})\b',   # 1989-04-12
    r'\b(\d{1,2}\s+(?:Jan|Feb|...|Dec)\w*\s+\d{4})\b',  # 12 April 1989
]
```

For each regex match, a 60-character lookback window is checked for any `DOB_CONTEXT_KEYWORDS` (e.g. `"birth"`, `"dob"`, `"d.o.b"`, `"born"`, `"date of birth"`, `"උපන් දිනය"`). Matches with a keyword in the window receive `priority=1` (anchored); all others receive `priority=0` (unanchored). The candidate list is sorted by priority descending.

**`extract(image_path)`** iterates the sorted candidates, calls `parse_dob()` on each, and returns the first parseable result as a `PaddleExtractionResult`:

```python
@dataclass
class PaddleExtractionResult:
    dob: str | None          # ISO 8601 date, or None
    candidate_count: int     # total regex matches found
    keyword_anchored: bool   # True if the winning match was preceded by a DoB keyword
    raw_text: str            # full OCR output (used for length check and debug)
```

### Step 4 — Escalation decision (`coordinator.py`)

`DoBCoordinator.extract_and_compare()` is the core orchestration method. After receiving the `PaddleExtractionResult`, it evaluates five escalation rules in order:

| Rule | Condition | Action |
|---|---|---|
| 1 | `len(raw_text.strip()) < ESCALATION_MIN_TEXT_LENGTH` (20 chars) | Escalate: `OCR_TEXT_TOO_SHORT` |
| 2 | `candidate_count == 0` | Escalate: `NO_CANDIDATES` |
| 3 | `dob is not None` and `keyword_anchored == True` | **Return Tier 1** — high confidence, no escalation |
| 4 | `candidate_count > ESCALATION_MAX_UNANCHORED_CANDIDATES` (1) and not anchored | Escalate: `MULTIPLE_UNANCHORED_CANDIDATES` |
| 5 | Single unanchored candidate | **Return Tier 1** — low confidence but acceptable |

Rules 3 and 5 exit early without invoking Florence-2. Rules 1, 2, and 4 trigger Tier 2 escalation.

### Step 5 — Tier 2: Florence-2 escalation (remote HTTP)

If escalation is triggered, the coordinator calls the remote Florence-2 service:

```python
async with httpx.AsyncClient(timeout=30.0) as client:
    response = await client.post(
        f"{self._florence_url}/extract/dob",
        json={"session_id": session_id, "id_image_url": id_image_url}
    )
```

The `FLORENCE_SERVICE_URL` environment variable must be set for Tier 2 to function. If it is not set, escalation is skipped and the result is treated as a Tier 2 failure.

### Step 6 — Result resolution (`coordinator.py`)

After Tier 2 returns, the coordinator computes a `ConfidenceTier` based on the combination of outcomes:

| Tier | Condition | `dob` returned |
|---|---|---|
| `TIER1_ANCHORED` | Paddle found keyword-anchored match; no escalation | Paddle's result |
| `TIER1_UNANCHORED` | Paddle found single unanchored match; no escalation | Paddle's result |
| `TIER2_CONFIRMED` | Both engines agree on the same date | Florence's result |
| `TIER2_OVERRODE` | Both found dates, but they disagree — Florence wins | Florence's result |
| `TIER2_ONLY` | Paddle had no candidates; Florence found the DoB alone | Florence's result |
| `TIER2_UNCONFIRMED` | Paddle had a candidate; Florence failed — Paddle's result is **NOT** used | `None` |
| `TIER2_FAILED` | Both engines failed | `None` |

> **`TIER2_UNCONFIRMED` design note:** When Florence is invoked but fails, Paddle's unverified candidate is deliberately discarded. Florence failing is treated as a negative signal — if the VLM couldn't find it, the regex candidate is likely not the DoB.

The coordinator returns a `CoordinatorResult` dataclass containing all these fields plus `dob_paddle`, `dob_florence`, `escalation_reason`, and `raw_paddle_text`.

### Step 7 — Age verification (`routes/verify.py`)

The route computes age from the extracted DoB using `compute_age()`:

```python
def compute_age(dob_str: str) -> int:
    dob = datetime.strptime(dob_str, "%Y-%m-%d").date()
    today = date.today()
    age = today.year - dob.year
    if (today.month, today.day) < (dob.month, dob.day):
        age -= 1
    return age
```

A guardian must be ≥ 18 years old. If the extracted age is below 18, the response is `success: false` with `AGE_BELOW_MINIMUM`. If extraction itself failed, the response is `success: false` with `DOB_EXTRACTION_FAILED`.

### Step 8 — Response

**Successful verification (DoB found, age ≥ 18):**
```json
{
  "success": true,
  "data": {
    "is_valid": true,
    "age_verified": true,
    "extracted_dob": "1989-04-12",
    "extracted_age": 36,
    "confidence_tier": "TIER1_ANCHORED",
    "tier_used": "TIER1",
    "escalation_reason": null
  },
  "error": null
}
```

**Failed — DoB not found:**
```json
{
  "success": false,
  "data": {
    "is_valid": false,
    "age_verified": false,
    "extracted_dob": null,
    "extracted_age": null,
    "confidence_tier": "TIER2_FAILED",
    "tier_used": "TIER2",
    "escalation_reason": "NO_CANDIDATES"
  },
  "error": { "code": "DOB_EXTRACTION_FAILED", "message": "No Date of Birth pattern found in the extracted text." }
}
```

---

## Debug Endpoint — `POST /debug/compare`

Only available when `ENABLE_SWAGGER=true`. Runs both Paddle and Florence independently (no coordinator logic) and returns their raw results side-by-side for accuracy analysis:

```json
{
  "success": true,
  "data": {
    "dob_paddle": "1989-04-12",
    "dob_florence": "1989-04-12",
    "raw_paddle_text": "REPUBLIC OF SRI LANKA\nDate of Birth: 12-04-1989\n..."
  },
  "error": null
}
```

This endpoint is not protected by authentication. Ensure `ENABLE_SWAGGER=false` in all production environments.

---

## Date Utilities (`utils/date_utils.py`)

**`parse_dob(raw_date)`** — converts a raw regex match or VLM answer into `YYYY-MM-DD`:
- Detects year-first vs day-first format using a leading-digit regex heuristic.
- Delegates to `python-dateutil` for fuzzy parsing of all common date string formats.
- Rejects future dates and dates more than 120 years in the past.

**`compute_age(dob_str)`** — computes exact age in whole years, correctly handling pre-birthday dates in the current year.

---

## Error Handling

All exceptions are centralised in `handlers/exceptions.py`.

**`http_exception_handler`** catches `HTTPException`s (503 on startup, 400 on bad image, 422 on validation) and returns the standard system schema.

**`unhandled_exception_handler`** catches any unhandled Python exception, logs the full traceback with `session_id`, and returns:

```json
{ "success": false, "data": null, "error": { "code": "INFERENCE_ERROR", "message": "Model inference failed unexpectedly." } }
```

---

## Escalation Constants (`services/constants.py`)

| Constant | Default | Description |
|---|---|---|
| `ESCALATION_MIN_TEXT_LENGTH` | `20` | Minimum characters in OCR output before trusting results |
| `ESCALATION_MAX_UNANCHORED_CANDIDATES` | `1` | Maximum unanchored date matches before treating the result as ambiguous |

These can be tuned based on real-world accuracy data from production traffic.

---

## Traceability

Every log statement includes `session_id` and a `tag` label (e.g. `"verify/id"`, `"coordinator"`). The same `session_id` passed from the NestJS backend flows all the way through to the Florence-2 service, creating a full cross-service audit trail. Use `grep session_id=<uuid>` across both service logs to reconstruct the full lifecycle of any request.