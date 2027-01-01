"""Structured best-effort logging for J.O.S.H.U.A. (#148).

Writes rotated log lines to ``~/.aim/logs/aim.log`` (override with
``AIM_LOG_PATH``; disable with ``AIM_NO_LOGS=1``). Setting ``AIM_DEBUG=1``
includes full tracebacks in the log file and mirrors concise diagnostics to
``stderr``. Logging helpers never raise so best-effort callers remain safe.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import os
import sys
import traceback

DEFAULT_MAX_BYTES = 2 * 1024 * 1024
DEFAULT_BACKUP_COUNT = 3

_LOGGER_NAME = "aim_joshua"
_TRUTHY = frozenset({"1", "true", "yes", "on"})


def is_debug_enabled() -> bool:
    """Return True when AIM_DEBUG is enabled in the environment."""
    return os.environ.get("AIM_DEBUG", "").strip().lower() in _TRUTHY


def resolve_log_path() -> str:
    """Resolve the active log file path, honoring AIM_LOG_PATH."""
    override = os.environ.get("AIM_LOG_PATH", "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    return os.path.join(os.path.expanduser("~"), ".aim", "logs", "aim.log")


class _SafeRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler resilient to Windows WinError 32 cross-process file locks (#200)."""

    def doRollover(self) -> None:
        try:
            super().doRollover()
        except (PermissionError, OSError):
            if self.stream is None:
                try:
                    self.stream = self._open()
                except OSError:
                    pass


def get_logger(
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    backup_count: int = DEFAULT_BACKUP_COUNT,
) -> logging.Logger:
    """Return the shared J.O.S.H.U.A. logger configured with rotating file output."""
    logger = logging.getLogger(_LOGGER_NAME)
    logger.setLevel(logging.DEBUG if is_debug_enabled() else logging.INFO)
    logger.propagate = False

    if os.environ.get("AIM_NO_LOGS", "").strip().lower() in _TRUTHY:
        for h in list(logger.handlers):
            logger.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass
        return logger

    target_path = resolve_log_path()
    current_handler = None
    for h in list(logger.handlers):
        if isinstance(h, RotatingFileHandler) and os.path.abspath(getattr(h, "baseFilename", "")) == target_path:
            current_handler = h
        else:
            logger.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass

    if current_handler is None:
        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        handler = _SafeRotatingFileHandler(
            target_path,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)s | %(message)s", datefmt="%Y-%m-%dT%H:%M:%S")
        )
        logger.addHandler(handler)

    return logger


def log_swallowed(context: str, exc: BaseException, *, level: int = logging.WARNING) -> None:
    """Record a best-effort suppressed exception without raising."""
    try:
        exc_type = type(exc).__name__
        summary = f"{context} | {exc_type}: {exc}"
        logger = get_logger()
        if is_debug_enabled():
            tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).rstrip()
            logger.log(level, "%s\n%s", summary, tb)
            print(f"[AIM_DEBUG] {summary}", file=sys.stderr)
        else:
            logger.log(level, "%s", summary)
    except Exception:
        # Logging must never break a best-effort caller.
        return
