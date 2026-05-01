# OCR Coordination Service — Deployment Guide

## Overview

The OCR Coordination Service is a **CPU-optimised gateway** for Date of Birth extraction. It resolves the majority of requests locally using PaddleOCR and only escalates to the remote `florence2-service` for complex cases. It is the primary entry point for the InrCliq consent verification pipeline — called directly by the NestJS backend.

- **Internal port:** `8001`
- **External port:** `8001` (both dev and prod; unlike florence2-service there is no offset)
- **Workers:** 1 per container
- **Approximate image size:** ~2.5–3.5 GB
- **Startup time:** ~30–60 s (first run downloads ~150 MB PaddleOCR models)
- **Dependencies:** Requires a running `florence2-service` reachable via `FLORENCE_SERVICE_URL` for Tier 2 escalation

---

## Resource Requirements

| Resource | Minimum | Recommended |
|---|---|---|
| vCPU | 2 | 4 |
| RAM | 2 GB | 4 GB |
| Disk (image + volumes) | 5 GB | 10 GB |
| GPU | Not required | Not required |

**RAM floor breakdown:**

| Component | Memory |
|---|---|
| PaddleOCR PP-OCRv5 weights | ~300 MB |
| PaddleOCR inference peak | ~500 MB |
| OS + Python + uvicorn runtime | ~1.0 GB |
| Per-request image buffer | ~100 MB |
| **Total floor** | **~2.0 GB** |

> This service is intentionally CPU-only. Decoupling it from Florence-2 reduces the RAM requirement of the gateway by ~4–5 GB compared to a unified architecture.

---

## Environment Variables

| Variable | Default | Required | Notes |
|---|---|---|---|
| `FLORENCE_SERVICE_URL` | `None` | Yes (for Tier 2) | URL of the running `florence2-service`. Example: `http://florence2-service:8001`. Without this, Tier 2 escalation is silently skipped and unresolvable IDs return `TIER2_FAILED`. |
| `ENABLE_SWAGGER` | `true` | No | Set to `false` in production. Disables `/docs`, `/openapi.json`, and the `/debug/compare` endpoint. |

---

## Docker Compose Variants

The service uses a **layered compose** pattern — the base file defines the service and the prod overlay adds only the differences.

### Local Dev
```bash
make build
make serve
# or: docker compose up
```
Swagger enabled. `FLORENCE_SERVICE_URL` is commented out by default — uncomment in `docker-compose.yml` to enable Tier 2 in local dev.

### Production
```bash
export OCR_GATEWAY_IMAGE=your-registry/ocr-gateway:latest
make serve-prod
# or: docker compose -f docker-compose.yml -f docker-compose.prod.yml up
```
Swagger disabled. Pulls a named image from your registry rather than building locally.

---

## Persistent Volumes

| Volume name | Mount path (in container) | Content | Size |
|---|---|---|---|
| `ocr_paddle_cache` | `/root/.paddleocr` | PP-OCRv5 English OCR models | ~150 MB |

PaddleOCR always downloads its models to `/root/.paddleocr` regardless of `HF_HOME`. Without this volume, the container re-downloads ~150 MB on every restart. Always declare it as a named Docker volume or cloud-provider persistent disk.

---

## Health Check

Configure your load balancer or orchestrator to poll:

```
GET /health  →  HTTP 200
```

Expected response:
```json
{
  "status": "ok",
  "paddle_model": "PP-OCRv5",
  "paddle_version": "3.0.x",
  "florence_service_url": "http://florence2-service:8001"
}
```

`florence_service_url` will be `null` if `FLORENCE_SERVICE_URL` is not set. This is not an error condition — the service will still handle Tier 1 requests — but Tier 2 escalation will be silently disabled.

---

## Network Configuration

### Connecting to the Florence-2 Service

Both services must be on the same Docker network (or VPC subnet) for service-to-service communication. In a shared Docker Compose setup:

```yaml
# In a shared docker-compose.override.yml or top-level compose:
networks:
  ocr-pipeline:
    driver: bridge

services:
  ocr-service:
    networks: [ocr-pipeline]
    environment:
      - FLORENCE_SERVICE_URL=http://florence2-service:8001

  florence-service:
    networks: [ocr-pipeline]
```

### Exposure

- **Port 8001** should be accessible from the NestJS backend (internal network only).
- **Port 8001** should **not** be exposed to the public internet.
- The `/debug/compare` endpoint is automatically hidden (HTTP 404) when `ENABLE_SWAGGER=false`.

---

## Startup Grace Period

PaddleOCR downloads its models on first startup (~150 MB) and loads them into memory. This takes approximately 30–60 seconds on a cold start. Configure your orchestrator accordingly:

- **Docker Compose:** `start_period: 60s` on the `healthcheck`.
- **ECS / Kubernetes:** `initialDelaySeconds: 60` on the liveness probe.

The `/health` endpoint returns `200` as soon as both `PaddleService` and `DoBCoordinator` are initialised.

---

## Scaling

- **Stateless:** No per-request state is held in memory between requests. Horizontal scaling is straightforward.
- **CPU bound:** PaddleOCR text recognition is the primary bottleneck. Scale via replica count (Docker Compose `replicas`, ECS task count, or Kubernetes HPA) rather than adding uvicorn workers.
- **Florence-2 dependency:** Scaling the OCR gateway horizontally increases Tier 2 call volume proportionally. Ensure the `florence2-service` replica count scales accordingly to avoid becoming a bottleneck.