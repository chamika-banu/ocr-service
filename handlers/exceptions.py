import logging
from fastapi import Request, HTTPException
from fastapi.responses import JSONResponse
from schemas import IDVerificationResponse, ErrorDetail

logger = logging.getLogger("ocr.exceptions")

async def http_exception_handler(request: Request, exc: HTTPException):
    """Handle standard HTTP exceptions with a structured response."""
    # We use a generic dict for the response to keep it compatible with different route responses
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "success": False,
            "data": None,
            "error": {
                "code": "REQUEST_ERROR",
                "message": str(exc.detail),
            },
        }
    )

async def unhandled_exception_handler(request: Request, exc: Exception):
    """
    Global handler for unexpected system errors.
    Logs the full traceback and returns a structured 500 response.
    """
    session_id = "unknown"
    # Try to extract session_id from request body if available
    try:
        # Note: request.body() is async, but this is a sync-looking context.
        # Better to have routes set request.state.session_id
        session_id = getattr(request.state, "session_id", "unknown")
    except:
        pass

    logger.exception("SYSTEM ERROR session_id=%s error=%s", session_id, exc)

    return JSONResponse(
        status_code=500,
        content={
            "success": False,
            "data": None,
            "error": {
                "code": "INFERENCE_ERROR",
                "message": "Model inference failed unexpectedly.",
            },
        },
    )
