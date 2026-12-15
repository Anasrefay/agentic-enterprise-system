"""Shared test setup: always run offline (no API calls, deterministic)."""
import os
import sys
from pathlib import Path

os.environ["LLM_MODE"] = "offline"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
