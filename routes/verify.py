import asyncio
import logging
import os

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from schemas import (
    ErrorDetail,
    IDVerificationData,
    IDVerificationRequest,
    IDVerificationResponse,
)
from utils.date_utils import compute_age
from utils.managed_file import managed_temp_file

logger = logging.getLogger("ocr.verify")
router = APIRouter(tags=["Verification"])

@router.post(
    "/verify/id",
    response_model=IDVerificationResponse,
    summary="Verify ID document and extract age",
    responses={
        200: {"description": "Pipeline ran — check `success` field for pass/fail"},
        500: {"description": "Unhandled system error during inference"},
    },
)
async def verify_id(request: Request, payload: IDVerificationRequest):
    """
    Tiered ID verification pipeline logic.
    """
    coordinator = getattr(request.app.state, "coordinator", None)
    service = getattr(request.app.state, "service", None)

    if coordinator is None or service is None:
        raise HTTPException(
            status_code=503,
            detail="Service is still initializing or failed to load models."
        )

    session_id = payload.session_id
    id_image_url = str(payload.id_image_url)
    
    # Store in request.state so the global exception handler can log it
    request.state.session_id = session_id
    request.state.tag = "verify/id"

    async with managed_temp_file(id_image_url, tag="verify/id") as tmp_path:
        logger.info(f"[verify/id] ID verification started: session_id={session_id}")
        
        try:
            coord_result = await asyncio.wait_for(
                coordinator.extract_and_compare(
                    image_path=tmp_path,
                    session_id=session_id,
                    id_image_url=id_image_url
                ),
                timeout=60.0
            )
        except asyncio.TimeoutError:
            logger.error(f"[verify/id] Inference timed out: session_id={session_id}")
            raise HTTPException(status_code=504, detail="Inference timed out.")
        except Exception as e:
            # We catch specific inference issues to wrap them, 
            # while unhandled system crashes will bubble up to the global handler.
            logger.error(f"[verify/id] Inference failed: session_id={session_id}: {e}")
            raise HTTPException(status_code=500, detail=f"Inference failed: {e}")

        logger.info(
            f"[verify/id] Verification pipeline completed: session_id={session_id}: "
            f"tier={coord_result.tier_used} confidence={coord_result.confidence_tier} "
            f"escalated={bool(coord_result.escalation_reason)} dob={coord_result.dob}"
        )

        data = IDVerificationData(
            is_valid=False,
            age_verified=False,
            extracted_dob=coord_result.dob,
            extracted_age=None,
            confidence_tier=coord_result.confidence_tier,
            tier_used=coord_result.tier_used,
            escalation_reason=coord_result.escalation_reason,
        )

        if coord_result.dob is None:
            return IDVerificationResponse(
                success=False,
                data=data,
                error=ErrorDetail(
                    code="DOB_EXTRACTION_FAILED",
                    message="No Date of Birth pattern found in the extracted text.",
                ),
            )

        age = compute_age(coord_result.dob)
        data.extracted_age = age

        if age < 18:
            return IDVerificationResponse(
                success=False,
                data=data,
                error=ErrorDetail(
                    code="AGE_BELOW_MINIMUM",
                    message="Guardian does not meet the minimum age requirement of 18.",
                ),
            )

        data.is_valid = True
        data.age_verified = True
        return IDVerificationResponse(success=True, data=data, error=None)
