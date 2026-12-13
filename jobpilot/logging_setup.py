"""Loguru setup: readable console output plus a rotating file in logs/."""
from __future__ import annotations

import sys
from pathlib import Path

from loguru import logger

_configured = False


def setup_logging(logs_dir: Path, level: str = "INFO") -> None:
    global _configured
    if _configured:
        return
    logger.remove()
    # Resolve sys.stderr at write time (it can be swapped, e.g. by test capture).
    logger.add(lambda msg: sys.stderr.write(msg), level=level.upper(), colorize=sys.stderr.isatty(),
               format="<green>{time:HH:mm:ss}</green> | <level>{level: <7}</level> | {message}")
    logs_dir.mkdir(parents=True, exist_ok=True)
    logger.add(logs_dir / "jobpilot.log", level="DEBUG", rotation="5 MB", retention=10,
               encoding="utf-8", format="{time:YYYY-MM-DD HH:mm:ss} | {level: <7} | {name}:{line} | {message}")
    _configured = True
