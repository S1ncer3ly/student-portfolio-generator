"""Process-wide startup: logging, native crash dumps, and HEIC plugin setup."""

from __future__ import annotations

import faulthandler
import gc
import logging
import os
import sys
import threading
from pathlib import Path

LOG_FILE_NAME = "portfolio_generator.log"
FAULT_LOG_FILE_NAME = "crash_debug.log"

_CONFIGURED = False
_FAULT_LOG_HANDLE = None
_HEIF_LOCK = threading.Lock()
_HEIF_READY = False
logger = logging.getLogger("portfolio_generator")


def rss_mb() -> float | None:
    """Return current resident memory in MiB when the OS exposes it."""
    status_path = Path("/proc/self/status")
    if status_path.exists():
        try:
            for line in status_path.read_text().splitlines():
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
        except (OSError, ValueError, IndexError):
            return None
    try:
        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # Linux reports KiB; macOS reports bytes.
        if sys.platform == "darwin":
            return usage / (1024.0 * 1024.0)
        return usage / 1024.0
    except Exception:
        return None


def log_memory(message: str) -> None:
    current = rss_mb()
    if current is None:
        logger.info(message)
    else:
        logger.info("%s | rss=%.1f MiB", message, current)


def release_memory() -> None:
    """Drop cyclic garbage after each student so RSS can fall before the next one."""
    gc.collect()


def ensure_heif_support() -> None:
    """Register the HEIF opener once, on one thread, before any photo work.

    Pillow's plugin registry is process-global and is not safe to mutate from
    worker threads. Registering at startup also keeps decode-thread counts low
    so a class run stays inside Streamlit Community Cloud memory limits.
    """
    global _HEIF_READY
    if _HEIF_READY:
        return
    with _HEIF_LOCK:
        if _HEIF_READY:
            return
        import pillow_heif

        pillow_heif.options.DECODE_THREADS = 1
        pillow_heif.register_heif_opener(thumbnails=True, decode_threads=1)
        _HEIF_READY = True
        logger.info("Registered pillow-heif opener (decode_threads=1)")


def configure_runtime() -> None:
    """Enable file logging and faulthandler. Safe to call on every Streamlit rerun."""
    global _CONFIGURED, _FAULT_LOG_HANDLE
    if _CONFIGURED:
        return

    log_path = Path(LOG_FILE_NAME)
    fault_path = Path(FAULT_LOG_FILE_NAME)

    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    if not any(isinstance(handler, logging.FileHandler) and getattr(handler, "baseFilename", "").endswith(LOG_FILE_NAME) for handler in root.handlers):
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    if not root.handlers or root.level == logging.NOTSET:
        root.setLevel(logging.INFO)
    logger.setLevel(logging.INFO)

    try:
        _FAULT_LOG_HANDLE = open(fault_path, "a", encoding="utf-8")
        faulthandler.enable(file=_FAULT_LOG_HANDLE, all_threads=True)
    except OSError as error:
        logger.warning("Could not enable faulthandler: %s", error)
        faulthandler.enable(all_threads=True)

    def _log_uncaught(exc_type, exc, tb):
        logger.exception("Uncaught exception", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = _log_uncaught

    if hasattr(threading, "excepthook"):
        def _log_thread_exception(args):
            logger.exception(
                "Uncaught thread exception in %s",
                getattr(args.thread, "name", "unknown"),
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )

        threading.excepthook = _log_thread_exception

    ensure_heif_support()
    _CONFIGURED = True
    log_memory(
        f"Runtime configured pid={os.getpid()} python={sys.version.split()[0]}"
    )
