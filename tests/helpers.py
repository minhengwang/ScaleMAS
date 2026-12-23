"""Shared test helpers. Run the suite from the repository root: python3 -m unittest discover -s tests"""
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Tests that drive the real mini-swe-agent DefaultAgent loop need the pinned package (requirements.txt). Everything
# else (datastore, prompts, tools, CLI validation, gate, budgets, scoring aggregation) runs without it.
HAVE_MINI = importlib.util.find_spec('minisweagent') is not None
needs_mini = unittest.skipUnless(HAVE_MINI, 'needs mini-swe-agent==2.4.6 (pip install -r requirements.txt)')
