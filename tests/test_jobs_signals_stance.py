import pandas as pd
import pytest

import stance_history
from web_dashboard.scheduler.jobs_signals import SIGNAL_STANCE_SOURCE, _record_signal_stance


@pytest.fixture
def calls(monkeypatch):
    seen = []

    def fake(postgres, **kwargs):
        seen.append(kwargs)
        return True

    monkeypatch.setattr(stance_history, "record_stance_safe", fake)
    return seen


def _signals(label, confidence=0.56):
    return {
        "overall_signal": label,
        "confidence": confidence,
        "structure": {"trend": "UPTREND"},
        "fear_risk": {"fear_level": "LOW"},
    }


@pytest.mark.parametrize(
    ("label", "stance"),
    [("BUY", "BULLISH"), ("SELL", "BEARISH"), ("WATCH", "WATCH"), ("HOLD", "NEUTRAL")],
)
def test_label_maps_to_stance(calls, label, stance) -> None:
    df = pd.DataFrame({"Close": [10.0, 11.5]})

    assert _record_signal_stance(object(), "AAPL", _signals(label), df) is True

    kw = calls[0]
    assert kw["source"] == SIGNAL_STANCE_SOURCE
    assert kw["stance"] == stance
    assert kw["ticker"] == "AAPL"
    assert kw["price_at_stance"] == 11.5


def test_confidence_is_metadata_not_dedupe_key(calls) -> None:
    _record_signal_stance(object(), "AAPL", _signals("BUY", 0.61), pd.DataFrame({"Close": [1.0]}))

    assert calls[0]["confidence"] is None
    assert calls[0]["metadata"]["confidence"] == 0.61
    assert calls[0]["metadata"]["trend"] == "UPTREND"


def test_no_postgres_or_unknown_label_records_nothing(calls) -> None:
    df = pd.DataFrame({"Close": [1.0]})

    assert _record_signal_stance(None, "AAPL", _signals("BUY"), df) is False
    assert _record_signal_stance(object(), "AAPL", _signals("MAYBE"), df) is False
    assert calls == []


def test_missing_price_still_records(calls) -> None:
    assert _record_signal_stance(object(), "AAPL", _signals("BUY"), pd.DataFrame({"Open": [1.0]})) is True
    assert calls[0]["price_at_stance"] is None
