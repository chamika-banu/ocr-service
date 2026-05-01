import httpx
import tempfile
import os
import logging
from fastapi import HTTPException
from PIL import Image

logger = logging.getLogger("ocr.download")

MAX_DIMENSION = 1024

async def download_image(url: str, suffix: str) -> str:
    """Downloads an image and downscales it if resolution exceeds MAX_DIMENSION."""
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp_path = tmp.name
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(url, timeout=15.0)
                response.raise_for_status()
                tmp.write(response.content)
        except httpx.HTTPStatusError as e:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise HTTPException(status_code=e.response.status_code, detail=f"Image download failed (status {e.response.status_code})")
        except Exception as e:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise HTTPException(status_code=400, detail=f"Failed to fetch image from URL: {e}")

    # Resolution guard: downscale outside the file handle so it's fully flushed first.
    try:
        with Image.open(tmp_path) as img:
            if max(img.size) > MAX_DIMENSION:
                logger.info(f"[ResolutionGuard] Image exceeds {MAX_DIMENSION}px; Downscaling image...")
                if suffix.lower() in (".jpg", ".jpeg"):
                    img.draft("RGB", (MAX_DIMENSION, MAX_DIMENSION))
                    img.load()
                img.thumbnail((MAX_DIMENSION, MAX_DIMENSION), Image.Resampling.LANCZOS)
                img.save(tmp_path, quality=85)
    except Exception:
        pass  # Continue with original if resizing fails

    return tmp_path