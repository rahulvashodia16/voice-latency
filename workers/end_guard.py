"""Optional check on manual Flux endpoint requests. Native ends remain authoritative."""


def defer_force(words, scores, covered_ms, last_sound_ms):
    """Use only the audio span and aligned scores from the latest primary update."""
    if covered_ms is None or covered_ms < last_sound_ms:
        return True
    # This tail has already been decoded during the quiet interval. Do not
    # add it to the microphone pause or schedule an additional timer.
    if covered_ms - last_sound_ms >= 160:
        return False
    score = scores[-1] if words and len(scores) == words else None
    return not (type(score) in (int, float) and 0.99 <= score <= 1)
