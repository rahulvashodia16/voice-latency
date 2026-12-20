"""Describe an acoustic gap without storing invented dialogue or caller words."""

GAP = (
    "An intervening caller turn was not understood here. It may have changed earlier details. "
    "If a current or most recent detail depends on what was lost, ask the caller to repeat that "
    "detail. Never present a pre-gap value as still current without later confirmation. "
    "You can report explicitly requested earlier information. Use later updates and answer "
    "self-contained questions normally. Do not mention a gap when it is irrelevant."
)


def context(history, gap_before=None, *, omit=False):
    """Build model input. The marker never comes from messages supplied by the caller."""
    if gap_before is None:
        return history.copy()
    if not 0 <= gap_before <= len(history):
        raise ValueError("Gap outside dialogue")
    return [
        *(history[:gap_before] if not omit else []),
        {"role": "system", "content": GAP},
        *history[gap_before:],
    ]
