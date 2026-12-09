"""The promotion rule: promote only a model that beats the baseline AND clearly beats the champion."""

from src.register import decide

BASELINE = 9.0


def test_first_model_is_promoted_if_it_beats_the_baseline():
    assert decide(4.6, None, BASELINE, 0.01)[0] is True


def test_model_worse_than_baseline_is_never_promoted():
    assert decide(9.5, None, BASELINE, 0.01)[0] is False
    assert decide(9.5, 10.0, BASELINE, 0.01)[0] is False  # even if the champion is worse still


def test_clear_improvement_is_promoted():
    assert decide(4.50, 4.60, BASELINE, 0.01)[0] is True  # 2.2% better


def test_tiny_improvement_is_not_promoted():
    promote, reason = decide(4.58, 4.60, BASELINE, 0.01)  # 0.4% better: probably noise
    assert promote is False
    assert "+0.43%" in reason


def test_worse_model_is_not_promoted():
    assert decide(4.70, 4.60, BASELINE, 0.01)[0] is False
