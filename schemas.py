from pydantic import BaseModel, HttpUrl, ConfigDict

# Base Configuration
class OCRBaseModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

# System & Error Models
class ErrorDetail(OCRBaseModel):
    code: str
    message: str

class HealthResponse(OCRBaseModel):
    status: str
    paddle_model: str
    paddle_version: str
    florence_service_url: str | None

# ID Verification Pipeline
class IDVerificationRequest(OCRBaseModel):
    session_id: str
    id_image_url: HttpUrl

class IDVerificationData(OCRBaseModel):
    is_valid: bool
    age_verified: bool
    extracted_dob: str | None
    extracted_age: int | None
    confidence_tier: str | None
    tier_used: str | None           # "tier1" or "tier2"
    escalation_reason: str | None   # None if Tier 1 resolved; explains why Florence was invoked

class IDVerificationResponse(OCRBaseModel):
    success: bool
    data: IDVerificationData | None
    error: ErrorDetail | None

# Debug & Comparison
class DebugCompareRequest(OCRBaseModel):
    session_id: str
    id_image_url: HttpUrl

class DebugCompareData(OCRBaseModel):
    dob_paddle: str | None
    dob_florence: str | None
    raw_paddle_text: str

class DebugCompareResponse(OCRBaseModel):
    success: bool
    data: DebugCompareData | None
    error: ErrorDetail | None
