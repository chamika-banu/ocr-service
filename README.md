# OCR Coordination Service (PaddleOCR + Florence-2)

[![FastAPI](https://img.shields.io/badge/FastAPI-005571?style=for-the-badge&logo=fastapi)](https://fastapi.tiangolo.com/)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg?style=for-the-badge&logo=python)](https://www.python.org/downloads/release/python-3110/)
[![Docker](https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white)](https://www.docker.com/)

A cost-optimised FastAPI microservice that extracts **Date of Birth (DoB)** from government-issued ID documents and verifies guardian age as part of the InrCliq consent verification pipeline. It acts as a **CPU-first gateway** — handling the majority of requests locally using PaddleOCR and only escalating to the remote `florence2-service` when the result is ambiguous.

---

## Role in the Pipeline

```text
InrCliq NestJS Backend
    │
    └──► POST ocr-service:8001/verify/id
              │
              ├── [Tier 1] PaddleOCR PP-OCRv5 + regex + keyword anchoring
              │       │
              │       ├── TIER1_ANCHORED  ──► return ✅  (keyword near date)
              │       └── TIER1_UNANCHORED ──► return ✅  (single unambiguous date)
              │
              └── [Tier 2 — escalation] ──► POST florence2-service:8001/extract/dob
                        │
                        ├── TIER2_CONFIRMED   ──► both agree ✅
                        ├── TIER2_OVERRODE    ──► Florence wins ✅
                        ├── TIER2_ONLY        ──► Florence found it alone ✅
                        ├── TIER2_UNCONFIRMED ──► Florence failed, Paddle candidate discarded ❌
                        └── TIER2_FAILED      ──► both engines failed ❌
```

---

## Key Features

- **Two-tier pipeline:** PaddleOCR resolves ~70–90% of clean IDs locally. Florence-2 is only called over the network for genuinely ambiguous cases, keeping costs low.
- **Spatial keyword anchoring:** Date candidates near "birth", "dob", "born", or "උපන් දිනය" are promoted to high-confidence matches, reducing false escalations.
- **Deterministic escalation rules:** Five explicit rules govern when Tier 2 is triggered — no magic thresholds buried in model scores.
- **Cross-engine arbitration:** When both engines return conflicting dates, Florence-2 is authoritative. When Florence fails on a Paddle candidate, the candidate is discarded rather than trusted.
- **Age verification built-in:** `/verify/id` computes exact age from the extracted DoB and enforces the ≥ 18 guardian minimum in a single response.
- **Session-aware logging:** Every log line includes `session_id` for end-to-end traceability across the NestJS backend, this service, and the Florence-2 service.
- **Ephemeral image handling:** Downloaded images are guaranteed to be deleted after each request via async context managers, preventing disk accumulation.

---

## Tech Stack

- **API:** [FastAPI](https://fastapi.tiangolo.com/) with async request handling
- **Tier 1:** [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) PP-OCRv5 (CPU-only, ~150 MB) — model version set via `ocr_version` in `services/paddle_service.py`
- **Tier 2:** Remote HTTP call to `florence2-service` ([microsoft/Florence-2-large-ft](https://huggingface.co/microsoft/Florence-2-large-ft) via DocVQA)
- **Image handling:** Pillow + pillow-heif (HEIC support), OpenCV
- **Date parsing:** python-dateutil with year-first detection heuristic
- **Containerisation:** Python-slim Docker image with PaddlePaddle CPU wheels

---

## File Structure

```text
ocr-service/
├── main.py                     # Entry point, FastAPI lifespan, model loading
├── coordinator.py              # DoBCoordinator — all orchestration and escalation logic
├── schemas.py                  # Pydantic I/O models (strict, extra="forbid")
├── requirements.txt            # Python dependencies
├── Dockerfile                  # CPU image
├── docker-compose.yml          # Local dev
├── docker-compose.prod.yml     # Production overlay
├── Makefile                    # Build/serve shortcuts
├── routes/
│   ├── health.py               # GET /health
│   ├── verify.py               # POST /verify/id — primary endpoint
│   └── debug.py                # POST /debug/compare — dev only
├── services/
│   ├── paddle_service.py       # PaddleOCR + regex extraction → PaddleExtractionResult
│   └── constants.py            # DOB_PATTERNS, DOB_CONTEXT_KEYWORDS, escalation thresholds
├── handlers/
│   └── exceptions.py           # Global structured JSON error handlers
├── utils/
│   ├── managed_file.py         # Download + auto-delete temp file context manager
│   ├── download.py             # httpx image downloader
│   └── date_utils.py           # parse_dob(), compute_age()
└── docs/
    ├── IMPLEMENTATION.md       # Full code walkthrough, pipeline logic, design decisions
    └── DEPLOYMENT.md           # Infrastructure sizing, volumes, environment variables
```

---

## API Endpoints

### `GET /health`
Service readiness and configuration status.

```json
{
  "status": "ok",
  "paddle_model": "PP-OCRv5",
  "paddle_version": "3.0.x",
  "florence_service_url": "http://florence2-service:8001"
}
```

### `POST /verify/id`
Full DoB extraction + age verification pipeline.

**Request:**
```json
{
  "session_id": "uuid-1234",
  "id_image_url": "https://cdn.example.com/id-docs/abc-123.jpg"
}
```

**Success (DoB found, age ≥ 18):**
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

**Failure (DoB not found):**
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

### `POST /debug/compare` *(dev only — hidden in production)*
Runs Paddle and Florence independently and returns their raw results for accuracy comparison.

---

## Confidence Tiers

| Tier | Meaning |
|---|---|
| `TIER1_ANCHORED` | Paddle found a date preceded by a DoB keyword (e.g. "Date of Birth: ...") |
| `TIER1_UNANCHORED` | Paddle found a single date with no keyword anchor — accepted at low confidence |
| `TIER2_CONFIRMED` | Florence confirmed Paddle's result — strong cross-engine agreement |
| `TIER2_OVERRODE` | Both found dates but disagreed — Florence's answer is used |
| `TIER2_ONLY` | Paddle found nothing; Florence extracted the DoB alone |
| `TIER2_UNCONFIRMED` | Florence failed; Paddle's candidate is **discarded** (not trusted without confirmation) |
| `TIER2_FAILED` | Both engines failed — no DoB extractable from this image |

---

## Getting Started

```bash
# Optional: set Florence URL for Tier 2 escalation
export FLORENCE_SERVICE_URL=http://florence2-service:8001

# Build and start
make build
make serve
# Service available at http://localhost:8001
```

### Production
```bash
export OCR_GATEWAY_IMAGE=your-registry/ocr-gateway:latest
make serve-prod
```

---

## Development Notes

- **Swagger UI:** Available at `http://localhost:8001/docs` when `ENABLE_SWAGGER=true` (default in dev).
- **Debug endpoint:** `POST /debug/compare` lets you run both models independently and compare their outputs — useful for accuracy auditing.
- **Postman collection:** `ocr_gateway.postman_collection.json` contains pre-built requests for all endpoints.
- **Model cache:** The `ocr_paddle_cache` volume persists PaddleOCR models at `/root/.paddleocr` — first startup downloads ~150 MB; subsequent startups load from cache in ~10–15 s.
- **Tier 2 disabled locally:** `FLORENCE_SERVICE_URL` is commented out in the default `docker-compose.yml`. Uncomment it if you have a local Florence-2 service running.

See `docs/IMPLEMENTATION.md` for a detailed walkthrough of the full pipeline logic and all design decisions, and `docs/DEPLOYMENT.md` for infrastructure sizing, volume setup, and production checklists.