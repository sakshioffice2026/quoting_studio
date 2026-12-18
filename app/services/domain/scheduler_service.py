"""
Background scheduler.

The payment scheduler (overdue marking and automatic invoicing) is removed
from the active workflow. start_scheduler() is kept as a no-op so the call in
app/__init__.py continues to work.
"""


def start_scheduler(app) -> None:
    """No background jobs are run in the PRD lifecycle."""
    return None