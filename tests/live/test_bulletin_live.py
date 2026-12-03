"""ClaudeWriter on the real Anthropic API: one bulletin, about 3 US cents (#24).

Runs with ``pytest -m live`` when the extra ``firms-client[claude]`` is
installed and ``ANTHROPIC_API_KEY`` is set; the weekly CI job has neither.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

from firms_client import draft_bulletin

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not os.environ.get("ANTHROPIC_API_KEY"), reason="no ANTHROPIC_API_KEY"),
]
SET = Path(__file__).parents[2] / "benchmarks" / "bulletins.json"


def test_a_real_event_gives_a_grounded_bulletin_in_italian() -> None:
    pytest.importorskip("anthropic")
    from firms_client import ClaudeWriter

    cases = json.loads(SET.read_text(encoding="utf-8"))["cases"]
    case = next(c for c in cases if c["id"] == "sicily-2025-07-largest")
    draft = asyncio.run(draft_bulletin(case["facts"], ClaudeWriter(), language="it"))
    assert draft.headline and draft.body and draft.key_facts and draft.caveats
    assert draft.grounded, draft.problems
    assert "Mazzarino" in draft.places_mentioned
