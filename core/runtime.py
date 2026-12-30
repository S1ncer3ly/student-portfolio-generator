"""Process-wide crash logging for the Streamlit app and launchers."""

from __future__ import annotations

import faulthandler
import logging
import os
import sys
from pathlib import Path

LOG_FILE_NAME = "portfolio_generator.log"
FAULT_FILE_NAME = "crash_faulthandler.log"

_CONFIGURED = False
_FAULT_FILE = None
_LOGGER = logging.getLogger("portfolio_generator")


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def log_path() -> Path:
    override = os.environ.get("PORTFOLIO_LOG_FILE")
    if override:
        return Path(override)
    return project_root() / LOG_FILE_NAME


def fault_log_path() -> Path:
    override = os.environ.get("PORTFOLIO_FAULT_LOG_FILE")
    if override:
        return Path(override)
    return project_root() / FAULT_FILE_NAME


def get_logger() -> logging.Logger:
    configure_runtime()
    return _LOGGER


def configure_runtime(announce: bool = True) -> None:
    """Enable file logging and faulthandler once per process."""
    global _CONFIGURED, _FAULT_FILE
    if _CONFIGURED:
        return

    log_file = log_path()
    fault_file = fault_log_path()
    log_file.parent.mkdir(parents=True, exist_ok=True)
    fault_file.parent.mkdir(parents=True, exist_ok=True)

    _LOGGER.setLevel(logging.INFO)
    _LOGGER.propagate = False
    if not any(isinstance(handler, logging.FileHandler) for handler in _LOGGER.handlers):
        handler = logging.FileHandler(log_file, encoding="utf-8")
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s [%(threadName)s] %(message)s")
        )
        _LOGGER.addHandler(handler)

    try:
        _FAULT_FILE = open(fault_file, "a", encoding="utf-8")
        faulthandler.enable(file=_FAULT_FILE, all_threads=True)
    except OSError as error:
        _LOGGER.warning("Could not enable faulthandler log at %s: %s", fault_file, error)
        faulthandler.enable(all_threads=True)

    def _log_unhandled(exc_type, exc, tb):
        _LOGGER.exception("Unhandled exception", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = _log_unhandled

    if hasattr(sys, "unraisablehook"):
        previous_unraisable = sys.unraisablehook

        def _log_unraisable(unraisable):
            _LOGGER.error(
                "Unraisable exception in %s: %s",
                getattr(unraisable, "object", None),
                getattr(unraisable, "exc_value", None),
            )
            previous_unraisable(unraisable)

        sys.unraisablehook = _log_unraisable

    if announce:
        _LOGGER.info(
            "Runtime configured (python=%s, executable=%s, pid=%s)",
            sys.version.split()[0],
            sys.executable,
            os.getpid(),
        )
    _CONFIGURED = True
