"""Re-export the deterministic explanations, which now live in scheduling.

The scheduling API explains its own outcomes (``SchedulePreview.explanation``),
so the logic moved to :mod:`scheduling.explain`. This module keeps the agent's
existing imports working.
"""

from scheduling.explain import (
    STATUS_TEXT,
    Shortfall,
    capacity_shortfalls,
    explain_changes,
    explain_infeasible,
    local_label,
)

__all__ = [
    "STATUS_TEXT",
    "Shortfall",
    "capacity_shortfalls",
    "explain_changes",
    "explain_infeasible",
    "local_label",
]
