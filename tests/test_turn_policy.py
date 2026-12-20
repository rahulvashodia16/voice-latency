"""General examples unrelated to any scored call."""

import math
import random
import struct

import pytest

from workers.turn_policy import Evidence, Floor, completion, identity, pause


def test_recognition_revision_changes_draft_identity_but_not_confirmed_text():
    evidence = Evidence()
    final = "Where's the tender document?"
    before = evidence.request(final)
    evidence.observe("Where's the tender", "primary")
    evidence.observe("Where's the tender document?", "primary")
    assert evidence.request(final) == before
    evidence.observe("Where's the tinder document?", "secondary")
    later = evidence.request(final)
    assert before != later
    assert "tinder" in later and final in later
    assert evidence.request(final) == later
    evidence.reset()
    assert evidence.request(final) == before


def test_short_primary_partial_and_word_confidence():
    evidence = Evidence()
    evidence.observe("Is the pear ripe", "primary")
    assert "pear" in evidence.request("Is the pair ripe?")
    assert "pear" not in evidence.request("Is the pair ripe?", scores=(0.9, 0.99, 0.998, 0.95))
    evidence.observe("Is the pear ripe", "secondary")
    assert "pear" in evidence.request("Is the pair ripe?", scores=(0.9, 0.99, 0.998, 0.95))


@pytest.mark.parametrize(
    "a,b",
    [
        ("twelve", "twenty"),
        ("yes", "no"),
        ("give", "don't"),
        ("-5", "+5"),
        ("stop", "start"),
        ("first", "third"),
        ("can", "can't"),
        ("us", "US"),
        ("at", "by"),
        ("increase", "decrease"),
        ("do", "undo"),
        ("2.3", "23"),
        ("Monday", "Sunday"),
        ("grams", "kilograms"),
        ("less", "more"),
        ("true", "false"),
        ("today", "tomorrow"),
        ("May", "March"),
    ],
)
def test_critical_tokens_are_never_alternative_content(a, b):
    evidence = Evidence()
    evidence.observe(f"Please send {a} for review", "primary")
    evidence.observe(f"Please send {a} for review", "secondary")
    text = f"Please send {b} for review."
    assert evidence.request(text) == text


def test_context_bounds_and_speculation_identity():
    evidence = Evidence()
    for i in range(300):
        evidence.observe(f"unrelated stale evidence {i}", "secondary")
    assert len(evidence.history) <= 48
    evidence.observe("Which museum holds the", "primary")
    assert evidence.request("Which stadium hosts the event?") == "Which stadium hosts the event?"
    assert identity("Can I  swim?") == identity("Can I swim")
    assert identity("I mean -4.2.") != identity("I mean 4.2.")
    assert identity("How about US") != identity("How about us")
    assert evidence.request("Which museum?") == "Which museum?"


def test_corrections_and_partial_word_endings():
    e = Evidence()
    e.observe("Use the wider", "secondary")
    assert e.request("Use the wider one") == "Use the wider one"
    e.observe("Please rate the loc", "primary")
    assert e.request("Please rate the location.") == "Please rate the location."
    e.observe("Could you enter the room", "primary")
    e.observe("Could you enter the room", "secondary")
    assert "room" in e.request("Could you enter the route?")
    e.reset()
    e.observe("Could you enter the room", "primary")
    assert e.request("Could you enter the route?") == "Could you enter the route?"
    assert e.request("Actually, try the route.") == "Actually, try the route."


def test_noise_adaptation_resumption_and_frame_size():
    rng = random.Random(10)
    floor = Floor()

    def frame(a):
        return memoryview(struct.pack("<160h", *(rng.randint(-a, a) for _ in range(160)))).cast("h")

    for _ in range(70):
        floor.push(frame(630), active=False)
    for _ in range(30):
        floor.push(frame(5100), active=True)
    assert floor.quiet == 0
    for _ in range(23):
        floor.push(frame(620), active=True)
    assert 200 <= floor.quiet <= 230
    floor.mark()
    floor.push(frame(2500), active=True)
    floor.push(frame(600), active=True)
    assert not floor.resumed
    for _ in range(5):
        floor.push(frame(2500), active=True)
    assert floor.resumed
    for _ in range(50):
        floor.push(frame(600), active=True)
    assert floor.resumed
    floor.mark()
    assert not floor.resumed
    with pytest.raises(ValueError):
        floor.push(frame(600)[:100], active=True)


def test_quiet_speech_and_stationary_dc():
    floor = Floor()
    for _ in range(70):
        floor.push([500] * 160, active=False)
    assert floor.quiet > 500
    floor.push([round(290 * math.sin(i / 4)) for i in range(160)], active=True)
    assert floor.quiet == 0


def test_semantic_patience_and_bounds():
    assert completion("Where can I take it?") == "direct"
    for text in ("How could I", "I'd like to", "Between", "And then...", "Tell me about"):
        assert completion(text) == "fragment"
    assert pause("It was already broken.", 220, direct=False) >= 900
    assert pause("Actually the smaller size.", 220, direct=False) >= 900
    assert pause("What size?", 220, direct=True) < 500
    assert pause("What size?", 600, direct=True) >= 600
    assert pause("I would like", 220, direct=False) >= 900


def test_speculation_is_bounded_and_rechecked_at_actual_phrase_time():
    from workers.turn_policy import Planner

    p = Planner(max_drafts=3, max_speech=1)
    r1, speak = p.observe("Which seat is available?", "primary", 0, eager=True)
    assert speak
    r2, _ = p.observe("Which seat is available tomorrow?", "primary", 0.11, eager=True)
    assert not p.audible_candidate(r1)
    assert p.audible_candidate(r2)
    assert not p.audible_candidate(r2)
    p.resume()
    assert not p.audible_candidate(r2)
    p.observe("What else is available?", "primary", 1, eager=True)
    assert not p.observe("Is there any later?", "primary", 2, eager=True)
    assert p.final("Is there any later?") == "Is there any later"
    assert p.spent == 3 and p.syntheses == 1
    p.resume(split=True)
    assert not p.evidence.history and not p.started
    assert p.spent == 3


def test_repeat_updates_are_one_recognizer():
    e = Evidence()
    for _ in range(20):
        e.observe("I need a hatstand.", "primary")
    text = "I need a handstand."
    assert e.request(text) == text
    e.observe("I need a hatstand.", "secondary")
    assert "hatstand" in e.request(text)


def test_hanging_prepositions_need_semantic_confirmation():
    for text in ("Which person should I mail this to?", "Did you see that?", "Is it paid for?"):
        assert completion(text) == "ambiguous"
        assert pause(text, 220) >= 900
        assert pause(text, 220, direct=True) == 220
        assert pause(text, 220, direct=False) >= 900
    for text in ("I'd like to?", "Could you think about the cost and?", "Something or?"):
        assert pause(text, 220, direct=True) >= 900


def test_completed_revision_gets_a_chance_within_a_decoder_period():
    from workers.turn_policy import Planner

    p = Planner()
    assert p.observe("Has the ferry departed?", "partial", 0)
    assert p.observe("Has the ferry departed yet?", "partial", 0.128)
    assert not p.observe("Has the ferry departed yet today?", "partial", 0.132)
    assert p.observe("Has the ferry departed yet today?", "primary", 0.14, eager=True)


def test_repeated_proper_name_signal_requires_anchored_independent_hearing():
    e = Evidence()
    a = "Who wrote the captain story?"
    b = "Who wrote the Capton story?"
    e.observe(b, "local")
    assert e.request(a, scores=[1] * 5) == a
    e.observe(b, "local")
    assert "Capton" in e.request(a, scores=[1] * 5)
    assert e.request("Who wrote the captain book?", scores=[1] * 5) == "Who wrote the captain book?"
    e.reset()
    assert e.request(a, scores=[1] * 5) == a
    for _ in range(3):
        e.observe("Set the Reading to Forty units.", "local")
    text = "Set the Reading to fourteen units."
    assert e.request(text) == text


def test_sentence_boundary_does_not_announce_a_condition_out_of_context():
    from workers.answer import boundary, qualification

    assert not boundary("Refunds are permitted only if,")
    assert not boundary("The daily rate is 93.")
    assert not boundary("The daily rate starts at 9,")
    assert not boundary("This depends on your country:")
    assert boundary("Refunds depend on the date.")
    for phrase in [
        "Yes, unless you are late.",
        "That requires a valid pass.",
        "I can't make changes.",
        "Access is subject to verification.",
    ]:
        assert qualification(phrase)
    assert not qualification("The gallery opens at six.")
    assert not qualification("There were forty-nine seats.")


def test_local_correction_and_apostrophe_get_a_new_opportunity():
    from workers.turn_policy import Planner

    p = Planner()
    assert p.observe("Where's the nearest subway station?", "local", 0)
    assert p.observe("Where’s the nearest subway entrance?", "local", 0.13)
    assert identity("What’s 4.5 times -6?") == identity("What's 4.5 times -6.")
    assert identity("It's gone") != identity("Its gone")
    assert identity("Us") != identity("US")


def test_withhold_costly_synthesis_during_weak_speech():
    from workers.turn_policy import Planner

    p = Planner()
    request, _ = p.observe("How many people made it?", "local", 0)
    assert not p.audible_candidate(request, quiet=0)
    assert p.audible_candidate(request, quiet=80)
    p.observe("How many people made it through?", "primary", 0.15, eager=True)
    assert not p.audible_candidate(request, quiet=200)


def test_connected_tail_is_quieted_without_hiding_a_real_restart():
    loud, quiet = [800, -800] * 80, [0] * 160
    floor = Floor()
    for _ in range(30):
        floor.push(loud, active=True)
    floor.mark(floor.total - 20)
    for _ in range(6):
        floor.push(loud, active=True)
    assert floor.quiet == 0
    for _ in range(15):
        floor.push(quiet, active=True)
    assert not floor.resumed
    for _ in range(3):
        floor.push(loud, active=True)
    assert floor.resumed
    floor.mark(floor.last_restart - 10)
    assert floor.resumed, "already-received restart beyond decoder coverage"
    floor.mark(floor.total)
    assert not floor.resumed
    for _ in range(15):
        floor.push(loud, active=True)
    assert floor.resumed, "sustained new speech must also block in the absence of a gap"


def test_force_does_not_get_a_second_tail_allowance():
    floor = Floor()
    for _ in range(15):
        floor.push([0] * 160, active=True)
    floor.mark()
    for _ in range(3):
        floor.push([900, -900] * 80, active=True)
    assert floor.resumed


def test_private_voice_needs_agreement_while_talking_and_no_longer_revision():
    from workers.turn_policy import Planner

    p = Planner(max_speech=1)
    q = "Which station is open?"
    request, _ = p.observe(q, "local", 0)
    assert not p.audible_candidate(request)
    p.observe(q, "primary", 0.25, confidence=0.04)
    assert p.audible_candidate(request)
    assert not p.audible_candidate(request)

    p = Planner()
    r, _ = p.observe(q, "primary", 0, eager=True)
    p.observe("Which station is open on Monday?", "local", 0.22)
    assert not p.audible_candidate(r, quiet=90)
    assert p.final(q) == r


def test_busy_lane_does_not_exhaust_optional_work():
    from workers.turn_policy import Planner

    p = Planner(max_drafts=1)
    r, _ = p.observe("What should we buy?", "primary", 0, eager=True)
    p.refused(r)
    p.refused(r)
    assert p.spent == 0 and not p.started
    assert p.observe("What should we buy today?", "primary", 1, eager=True)
    assert p.spent == 1


def test_late_primary_window_cannot_erase_uncovered_continuous_speech():
    voice, silence = [900, -900] * 80, [0] * 160
    floor = Floor()
    for t in [silence] * 16 + [voice] * 60 + [silence] * 74:
        floor.push(t, active=True)
    assert floor.last_restart == 170
    floor.mark(380)
    assert floor.resumed
    floor.mark(670)
    assert not floor.resumed, "short connected tail belongs to the last phone"
    floor.mark(760)
    assert not floor.resumed


def test_one_post_endpoint_click_is_not_sustained_speech():
    voice, silence = [900, -900] * 80, [0] * 160
    floor = Floor()
    for t in [voice] * 40 + [silence] * 15 + [voice] + [silence] * 20:
        floor.push(t, active=True)
    floor.mark(400)
    assert not floor.resumed


def test_conditional_hold_distinguishes_policy_from_fact_or_system_limitation():
    from workers.answer import reversal_risk

    for sentence in [
        "Yes, unless you already used it.",
        "No, access is forbidden.",
        "Yes, you can enter the lounge.",
        "No returns after the first day.",
        "Yes, we accept transfers.",
        "No, members must have an ID.",
        "I can't issue a refund if the time limit has passed.",
        "A repair requires proof of purchase.",
        "No.",
    ]:
        assert reversal_risk(sentence), sentence
    for sentence in [
        "Yes, the concert ends at midnight.",
        "No, it starts at seven.",
        "The store closes at five, but I can't confirm the holiday hours.",
        "I can't read a device, because I cannot access private data.",
        "I can't place an order.",
        "The distance is forty miles.",
    ]:
        assert not reversal_risk(sentence), sentence


def test_assisted_planner_saves_private_work_for_longer_ongoing_hypotheses():
    from workers.turn_policy import Planner

    policy = Planner(coordinate=True)
    assert not policy.observe("Where is the", "local", 10)
    assert not policy.observe("Where is my place?", "primary", 10.01, confidence=0.04)
    assert policy.observe("Where is my place on the map?", "local", 10.2)
    assert not policy.observe("Where is my place?", "primary", 10.3, confidence=0.15)
    assert policy.observe("Where is my place?", "primary", 10.4, eager=True)
    # An old preview cannot starve the newer revision or a completed short request.
    assert policy.observe("Where is the spot?", "primary", 10.7, confidence=0.13)
    assert policy.observe("Which one?", "primary", 10.8, quiet=140)
    policy.resume(split=True)
    assert not policy.observe("Where is my place? My.", "local", 11, segment=1)
    assert policy.observe("When are you open?", "local", 11.5)
    assert policy.spent == 5
    assert policy.final("Is it still open?") == "Is it still open"


def test_coordinated_planner_retains_quota_for_late_revisions():
    from workers.turn_policy import Planner

    policy = Planner(coordinate=True, max_drafts=6)
    for i in range(4):
        assert policy.observe(f"How far is stop {i}?", "local", i)
    assert not policy.observe("How far is stop five?", "local", 6)
    assert policy.observe("How far is stop six?", "primary", 6.05, confidence=0.1)
    assert policy.observe("How far is stop seven?", "primary", 6.1, eager=True)
    assert not policy.observe("How far is stop eight?", "primary", 7, eager=True)
    assert policy.final("How far is stop nine?") == "How far is stop nine"


def test_carry_preserves_an_aligned_acoustic_alternative_only_with_its_exact_prefix():
    import json

    from workers.turn_policy import Planner

    p = Planner(coordinate=True)
    p.observe("I reported the leak.", "local", 1)
    primary = "I reported the leek."
    # Before a confirmed split, the end word could be unfinished.
    assert p.final(primary, [1] * 4) == identity(primary)
    p.resume(split=True, prefix=primary)
    q = "I reported the leek. Where is the maintenance team?"
    hint = json.loads(p.final(q))
    assert hint == dict(transcript=identity(q), uncertain_word="leek", other_hearing="leak")
    assert (
        p.final("I reported the rest. Where is the maintenance team?")
        == "I reported the rest. Where is the maintenance team"
    )
    assert p.final("Where is the maintenance team?") == "Where is the maintenance team"
    assert p.observe(q, "primary", 2, eager=True)[0] == p.final(q)
    p.resume(split=True)
    assert p.final(q) == identity(q)


@pytest.mark.parametrize(
    "local,primary",
    [
        ("I sent the twenty.", "I sent the twelve."),
        ("I sent the rain", "I sent the rail."),
        ("I sent the payment.", "I sent the rail."),
        ("I saw the maid.", "I sent the mail."),
        ("I sent the rails.", "I sent the rail."),
        ("I said the mine.", "I said the nine."),
        ("I want to start.", "I want to stop."),
    ],
)
def test_split_does_not_restore_numeric_action_or_unaligned_guess(local, primary):
    from workers.turn_policy import Planner

    p = Planner(coordinate=True)
    p.observe(local, "local", 0)
    p.resume(split=True, prefix=primary)
    q = primary + " What should I do now?"
    assert p.final(q) == identity(q)
