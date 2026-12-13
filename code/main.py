"""
main.py
-------
Primary CLI entrypoint for the campaign planning pipeline.
Delegates directly to code/run.py so both `python3 code/main.py` and `python3 code/run.py`
produce /output.csv, evaluation reports, usage reports, and logs identically.
"""

from __future__ import annotations

import json

try:
    from .run import run_full_pipeline
except ImportError:
    from run import run_full_pipeline


if __name__ == "__main__":
    summary = run_full_pipeline(use_llm=True)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
