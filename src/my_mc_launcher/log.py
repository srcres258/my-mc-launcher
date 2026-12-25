"""Redacted frontend file logging setup."""

import logging
from pathlib import Path

from .errors import LocalEnvironmentError


def configure_logging(log_file: Path) -> logging.Logger:
    """Configure a small high-level logger without capturing backend output."""

    logger = logging.getLogger("my_mc_launcher")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    try:
        handler = logging.FileHandler(log_file, encoding="utf-8")
    except OSError as exc:
        raise LocalEnvironmentError(f"cannot open log file {log_file}: {exc}") from exc
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    )
    logger.addHandler(handler)
    return logger
