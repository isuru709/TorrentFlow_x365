import os
import logging
import shutil
from pathlib import Path
from typing import Optional
from tempfile import TemporaryDirectory
from contextlib import contextmanager

logger = logging.getLogger("media-cookies")


class CookieManager:
    """Manages optional, privately configured media cookies."""

    @staticmethod
    def get_cookie_path() -> Optional[Path]:
        configured_path = os.getenv("MEDIA_COOKIE_FILE", "").strip()

        if not configured_path:
            return None

        path = Path(configured_path)

        if not path.is_file():
            logger.warning("Configured media cookie file not found")
            return None

        try:
            with path.open("r", encoding="utf-8-sig") as file:
                header = file.readline().strip()

            if header not in (
                "# Netscape HTTP Cookie File",
                "# HTTP Cookie File",
            ):
                logger.warning("Invalid media cookie file format")
                return None

            return path

        except (OSError, UnicodeError):
            logger.warning("Unable to read media cookie file")
            return None

    @staticmethod
    @contextmanager
    def apply_cookie_options(
        options: dict,
        cookie_path: Optional[Path]
    ):
        if cookie_path is None:
            logger.info(
                "Media authentication: anonymous mode"
            )
            yield
            return

        with TemporaryDirectory(
            prefix="media-cookies-"
        ) as temp_dir:

            temporary_file = Path(temp_dir) / "cookies.txt"

            shutil.copyfile(cookie_path, temporary_file)
            temporary_file.chmod(0o600)

            options["cookiefile"] = str(temporary_file)

            logger.info(
                "Media authentication: cookie file supplied"
            )

            try:
                yield
            finally:
                options.pop("cookiefile", None)

    
    @staticmethod
    def get_cookie_status() -> dict:
        path = CookieManager.get_cookie_path()

        return {
            "configured": bool(
                os.getenv("MEDIA_COOKIE_FILE", "").strip()
            ),
            "exists": path is not None,
        }