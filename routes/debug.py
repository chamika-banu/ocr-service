import asyncio
import logging
import os

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from schemas import (
    DebugCompareData,
    DebugCompareRequest,
    DebugCompareResponse,
    ErrorDetail,
)
from utils.managed_file import managed_temp_file

logger = logging.getLogger("ocr.debug")
SWAGGER_ENABLED = os.getenv("ENABLE_SWAGGER", "true").lower() == "true"

router = APIRouter(tags=["Debug"], include_in_schema=SWAGGER_ENABLED)

@router.post(
    "/debug/compare",
    response_model=DebugCompareResponse,
    summary="Run both models independently and compare their DoB extractions — dev/debug use",
)
async def debug_compare(request: Request, payload: DebugCompareRequest):
    if not SWAGGER_ENABLED:
        raise HTTPException(status_code=404)

    coordinator = getattr(request.app.state, "coordinator", None)
    service = getattr(request.app.state, "service", None)

    if coordinator is None or service is None:
        raise HTTPException(
            status_code=503,
            detail="Service is still initializing or failed to load models."
        )

    session_id = payload.session_id
    id_image_url = str(payload.id_image_url)

    # Store in request.state for global exception monitoring
    request.state.session_id = session_id
    request.state.tag = "debug/compare"

    async with managed_temp_file(id_image_url, tag="debug/compare") as tmp_path:
        try:            
            return await asyncio.wait_for(
                _run_debug_compare(
                    tmp_path, 
                    session_id, 
                    id_image_url, 
                    coordinator, 
                    service
                ),
                timeout=60.0
            )
        except asyncio.TimeoutError:
            logger.error(f"[debug/compare] Debug pipeline timed out: session_id={session_id}")
            raise HTTPException(status_code=504, detail="Debug pipeline timed out.")

async def _run_debug_compare(tmp_path, session_id, id_image_url, coordinator, service):
    """Internal helper to run both models for comparison."""
    # Step 1: PaddleOCR
    paddle_result = await asyncio.to_thread(
        coordinator._paddle.extract, tmp_path
    )

    # Step 2: Florence-2-base DocVQA (Remote)
    dob_florence = None
    if coordinator._florence_url:
        try:            
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    f"{coordinator._florence_url.rstrip('/')}/extract/dob",
                    json={
                        "session_id": session_id,
                        "id_image_url": id_image_url
                    }
                )
                response.raise_for_status()
                res_json = response.json()
                if res_json.get("success") and res_json.get("data"):
                    dob_florence = res_json["data"].get("dob")
        except Exception as e:
            logger.error(f"[debug/compare] Florence-2 escalation failed: {e}")

    return DebugCompareResponse(
        success=True,
        data=DebugCompareData(
            dob_paddle=paddle_result.dob,
            dob_florence=dob_florence,
            raw_paddle_text=paddle_result.raw_text,
        ),
        error=None,
    )
