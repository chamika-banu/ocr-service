import logging
import os
from contextlib import asynccontextmanager
from utils.download import download_image

logger = logging.getLogger("ocr.utils.managed_file")

@asynccontextmanager
async def managed_temp_file(image_url: str, suffix: str = ".jpg", tag: str = "ocr"):
    """
    Downloads an image to a temporary file and ensures its deletion on exit.
    """
    tmp_path = None
    try:
        tmp_path = await download_image(image_url, suffix)
        yield tmp_path
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
                logger.debug(f"[{tag}] Cleaned up temp file: {tmp_path}")
            except Exception as e:
                logger.warning(f"[{tag}] Failed to cleanup temp file {tmp_path}: {e}")
