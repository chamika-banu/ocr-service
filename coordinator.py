from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from typing import Literal

import httpx

from services.constants import (
    ESCALATION_MAX_UNANCHORED_CANDIDATES,
    ESCALATION_MIN_TEXT_LENGTH,
)
from services.paddle_service import PaddleService

logger = logging.getLogger("ocr.coordinator")

ConfidenceTier = Literal[
    # Tier 1 outcomes (Florence not invoked)
    "TIER1_ANCHORED",      # Paddle found a date with a nearby DoB keyword; high confidence
    "TIER1_UNANCHORED",    # Paddle found a single date candidate with no keyword anchor

    # Tier 2 outcomes (Florence was invoked) 
    "TIER2_CONFIRMED",     # Florence and Paddle agree on the same DoB
    "TIER2_OVERRODE",      # Florence and Paddle disagreed; Florence wins as ground truth
    "TIER2_ONLY",          # Paddle found nothing; Florence extracted the DoB alone
    "TIER2_UNCONFIRMED",   # Florence failed; Paddle's unverified candidate is NOT used. dob=None
    "TIER2_FAILED",        # Both engines failed; no DoB returned. dob=None
]

@dataclass
class CoordinatorResult:
    dob: str | None
    confidence_tier: ConfidenceTier
    dob_florence: str | None   # populated only when Tier 2 was invoked
    dob_paddle: str | None
    tier_used: Literal["TIER1", "TIER2"]
    escalation_reason: str | None  # None if Tier 1 succeeded; explains why Tier 2 was triggered
    raw_paddle_text: str           # raw OCR text from PaddleOCR (exposed via /debug/compare)


class DoBCoordinator:
    """
    Tiered DoB extraction coordinator.

    Tier 1 – PaddleOCR + regex + spatial heuristics (fast, CPU-only)
    Runs first on every request. Escalates to Tier 2 if ANY of:
      • No date candidates found in the OCR text
      • Raw OCR text is too short (likely blurry/cropped image)
      • Multiple date candidates found and NONE is keyword-anchored
        (i.e., cannot distinguish DoB from expiry/issue dates)

    Tier 2 – Florence-2-base DocVQA (escalation only, ~10–30% of requests)
    Invoked only when Tier 1 cannot produce a confident result.
    Florence-2-base reads the document as a whole and directly answers
    "What is the date of birth?", bypassing regex entirely.
    """

    def __init__(
        self,
        paddle: PaddleService,
        florence_url: str | None = None,
    ) -> None:
        self._paddle = paddle
        self._florence_url = florence_url or os.getenv("FLORENCE_SERVICE_URL")
        print(f"[DoBCoordinator] Initialized. Florence URL: {self._florence_url}")

    def _should_escalate(self, paddle_result) -> tuple[bool, str | None]:
        """
        Evaluate whether the Tier 1 result is confident enough to trust.
        Returns (should_escalate, reason_string).
        """
        raw_text = paddle_result.raw_text

        # Rule 1: OCR text too short — image quality likely too poor for regex
        if len(raw_text.strip()) < ESCALATION_MIN_TEXT_LENGTH:
            return True, "OCR_TEXT_TOO_SHORT"

        # Rule 2: No date candidates found at all
        if paddle_result.candidate_count == 0:
            return True, "NO_CANDIDATES"

        # Rule 3: Paddle found a result, but it's keyword-anchored → high confidence
        if paddle_result.dob is not None and paddle_result.keyword_anchored:
            return False, None  # Tier 1 high confidence — no escalation

        # Rule 4: Multiple unanchored candidates — ambiguous (could be expiry, issue, dob)
        if (
            paddle_result.candidate_count > ESCALATION_MAX_UNANCHORED_CANDIDATES
            and not paddle_result.keyword_anchored
        ):
            return True, "MULTIPLE_UNANCHORED_CANDIDATES"

        # Rule 5: Single unanchored candidate — low confidence but proceed without escalation
        # (escalating for every unanchored match would over-invoke Florence)
        return False, None

    async def extract_and_compare(self, image_path: str, session_id: str, id_image_url: str | None = None) -> CoordinatorResult:
        loop = asyncio.get_event_loop()

        # Tier 1: PaddleOCR + regex
        paddle_result = await loop.run_in_executor(
            None, self._paddle.extract, image_path
        )

        logger.info(
            f"[coordinator] session_id={session_id} Paddle extracted text_len={len(paddle_result.raw_text)} "
            f"candidates={paddle_result.candidate_count} anchored={paddle_result.keyword_anchored}"
        )

        escalate, escalation_reason = self._should_escalate(paddle_result)

        if not escalate:
            # Tier 1 is confident enough — return without invoking Florence
            tier = "TIER1_ANCHORED" if paddle_result.keyword_anchored else "TIER1_UNANCHORED"
            return CoordinatorResult(
                dob=paddle_result.dob,
                confidence_tier=tier,
                dob_florence=None,
                dob_paddle=paddle_result.dob,
                tier_used="TIER1",
                escalation_reason=None,
                raw_paddle_text=paddle_result.raw_text,
            )

        # Tier 2: Florence-2-base DocVQA (Remote Escalation)
        logger.info(f"[coordinator] session_id={session_id} ESCALATING to Florence-2 Reason: {escalation_reason}")
        
        dob_florence = None
        if self._florence_url and id_image_url:
            try:
                async with httpx.AsyncClient(timeout=30.0) as client:
                    response = await client.post(
                        f"{self._florence_url.rstrip('/')}/extract/dob",
                        json={
                            "session_id": session_id,
                            "id_image_url": id_image_url
                        }
                    )
                    response.raise_for_status()
                    result = response.json()
                    if result.get("success") and result.get("data"):
                        dob_florence = result["data"].get("dob")
                        logger.info(f"[coordinator] session_id={session_id} Florence-2 returned dob={dob_florence}")
                    else:
                        logger.error(f"[coordinator] Florence-2 returned error: {result.get('error')}")
            except Exception as e:
                logger.error(f"[coordinator] session_id={session_id} Florence-2 escalation failed: {e}")
        else:
            logger.warning(f"[coordinator] session_id={session_id} Florence-2 escalation skipped: FLORENCE_SERVICE_URL not set")

        # Sub-case A: Florence found a DoB
        if dob_florence is not None:
            if paddle_result.dob is not None and dob_florence == paddle_result.dob:
                # Both engines agree — strong cross-engine confirmation
                return CoordinatorResult(
                    dob=dob_florence,
                    confidence_tier="TIER2_CONFIRMED",
                    dob_florence=dob_florence,
                    dob_paddle=paddle_result.dob,
                    tier_used="TIER2",
                    escalation_reason=escalation_reason,
                    raw_paddle_text=paddle_result.raw_text,
                )
            elif paddle_result.dob is not None and dob_florence != paddle_result.dob:
                # Both found dates but disagree — Florence wins as ground truth
                return CoordinatorResult(
                    dob=dob_florence,
                    confidence_tier="TIER2_OVERRODE",
                    dob_florence=dob_florence,
                    dob_paddle=paddle_result.dob,
                    tier_used="TIER2",
                    escalation_reason=escalation_reason,
                    raw_paddle_text=paddle_result.raw_text,
                )
            else:
                # Florence found a DoB; Paddle had no candidates at all
                return CoordinatorResult(
                    dob=dob_florence,
                    confidence_tier="TIER2_ONLY",
                    dob_florence=dob_florence,
                    dob_paddle=None,
                    tier_used="TIER2",
                    escalation_reason=escalation_reason,
                    raw_paddle_text=paddle_result.raw_text,
                )

        # Sub-case B: Florence failed to extract a DoB
        if paddle_result.dob is not None:
            # Paddle had a candidate but Florence couldn't confirm it — treat as no result.
            # Florence's failure is a negative signal; the unverified candidate is not used.
            return CoordinatorResult(
                dob=None,
                confidence_tier="TIER2_UNCONFIRMED",
                dob_florence=None,
                dob_paddle=paddle_result.dob,  # preserved for audit visibility
                tier_used="TIER2",
                escalation_reason=escalation_reason,
                raw_paddle_text=paddle_result.raw_text,
            )

        # Sub-case C: Both engines failed — no DoB available
        return CoordinatorResult(
            dob=None,
            confidence_tier="TIER2_FAILED",
            dob_florence=None,
            dob_paddle=None,
            tier_used="TIER2",
            escalation_reason=escalation_reason,
            raw_paddle_text=paddle_result.raw_text,
        )