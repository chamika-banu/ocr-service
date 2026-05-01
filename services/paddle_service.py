from __future__ import annotations

import re
from dataclasses import dataclass

import paddle
import paddleocr
from paddleocr import PaddleOCR

from .constants import DOB_CONTEXT_KEYWORDS, DOB_PATTERNS
from utils.date_utils import parse_dob


@dataclass
class PaddleExtractionResult:
    """
    Rich result from Tier 1 extraction.

    The coordinator uses these fields to decide whether to escalate to Tier 2:
    - dob: extracted date in 'YYYY-MM-DD' format, or None
    - candidate_count: total number of date-pattern matches found in the text
    - keyword_anchored: True if the winning match was preceded by a DoB keyword
                        (e.g. "birth", "dob") within 60 characters
    - raw_text: full OCR text — used for escalation length check and debug logging
    """
    dob: str | None
    candidate_count: int
    keyword_anchored: bool
    raw_text: str


class PaddleService:
    model_name = "PP-OCRv5"

    def __init__(self) -> None:
        ocr_version = 'PP-OCRv5'
        
        print(f"[PaddleService] Downloading/Loading {ocr_version} models... (This is ~150MB and may take a moment if not cached!)")

        # use_textline_orientation=True handles rotated/tilted ID photos (replaces use_angle_cls).
        # ocr_version='PP-OCRv5' explicitly requests the latest model.       
        self._ocr_en = PaddleOCR(
            lang='en', 
            ocr_version=ocr_version,
            use_textline_orientation=True,             
        )
        self.version = str(getattr(paddleocr, '__version__', 'unknown'))
        print(f"[PaddleService] {ocr_version} (v{self.version}) ready.")

    def _run_ocr(self, image_path: str) -> str:
        """Run PaddleOCR and return all recognised text as a single string."""
        result = self._ocr_en.ocr(image_path)
        
        if not result:
            return ""
        
        lines = []
        for item in result:
            # Case 1: OCRResult object (Paddle 3.x standard) - has rec_texts list
            if hasattr(item, 'rec_texts') or (isinstance(item, dict) and 'rec_texts' in item):
                # result behaves like a dict or has the attribute
                texts = getattr(item, 'rec_texts', None) or item.get('rec_texts', [])
                if isinstance(texts, list):
                    lines.extend([str(t) for t in texts if t])
                continue

            # Case 2: Legacy v2 format [[box, (text, score)], ...]
            if isinstance(item, list):
                for line in item:
                    if isinstance(line, list) and len(line) > 1 and isinstance(line[1], tuple):
                        lines.append(str(line[1][0]))
                continue

            # Case 3: Singular dict/object fallback
            text = None
            if isinstance(item, dict):
                text = item.get('transcription') or item.get('text')
            elif hasattr(item, 'rec_text'):
                text = item.rec_text
            
            if text:
                lines.append(str(text))

        full_text = "\n".join(lines)        
        return full_text

    def _extract_candidates(self, text: str) -> list[tuple[int, str]]:
        """
        Run regex sweep over OCR text. Returns a list of (priority, date_str) tuples.
        Priority 1 = keyword-anchored (near a DoB context keyword), 0 = unanchored.
        """
        text_lower = text.lower()
        candidates: list[tuple[int, str]] = []

        for pattern in DOB_PATTERNS:
            for match in re.finditer(pattern, text, re.IGNORECASE):
                start = match.start()
                window = text_lower[max(0, start - 60):start]
                priority = 0
                for kw in DOB_CONTEXT_KEYWORDS:
                    if kw in window:
                        priority = 1
                        break
                candidates.append((priority, match.group(1)))

        # Sort by priority descending — keyword-anchored matches first
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates


    def extract(self, image_path: str) -> PaddleExtractionResult:
        """
        Run PaddleOCR on the image and return a rich PaddleExtractionResult.

        The coordinator uses this to decide whether to escalate to Florence-2:
        - If dob is None → escalate (no date found)
        - If raw_text is very short → escalate (poor OCR quality)
        - If candidate_count > threshold and not keyword_anchored → escalate (ambiguous)
        - Otherwise → Tier 1 result is trusted, Florence-2 is not invoked
        """
        raw_text = self._run_ocr(image_path)
        candidates = self._extract_candidates(raw_text)

        dob: str | None = None
        keyword_anchored = False

        for priority, raw_date in candidates:
            parsed = parse_dob(raw_date)
            if parsed:
                dob = parsed
                keyword_anchored = priority == 1
                break

        return PaddleExtractionResult(
            dob=dob,
            candidate_count=len(candidates),
            keyword_anchored=keyword_anchored,
            raw_text=raw_text,
        )

