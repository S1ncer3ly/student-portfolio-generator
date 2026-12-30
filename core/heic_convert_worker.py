"""Decode one HEIC file in a child process.

A native crash in libheif/pillow-heif then kills only this worker, and the
Streamlit parent can skip the photo instead of disappearing with no traceback.
"""

from __future__ import annotations

import sys

from core.runtime import configure_runtime
from core.utils.portfolio_helpers import convert_heic_to_jpg_inprocess


def main(argv: list[str] | None = None) -> int:
    configure_runtime(announce=False)
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print("usage: python -m core.heic_convert_worker INPUT OUTPUT", file=sys.stderr)
        return 2

    errors: list[str] = []
    if convert_heic_to_jpg_inprocess(args[0], args[1], errors):
        return 0

    print(errors[0] if errors else "HEIC conversion failed", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
