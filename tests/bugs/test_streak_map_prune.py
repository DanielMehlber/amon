"""Regression: aggregator streak map must prune stale anomaly ids."""

import pytest
from amon.runtime.aggregate import EventAggregator, Reading, SuppressionRules

RULES = SuppressionRules(
    {
        "temporal/flicker": ["*"],
        "temporal/noise": ["temporal/contrast", "hud/*"],
        "hud/#/size": ["hud/#/text", "hud/#/position"],
        "hud/#/position": ["hud/#/text"],
    }
)

def make_aggregator(**overrides):
    config = {"cooldown_seconds": 0.5, "min_duration_seconds": 0.4, "suppresses": {}}
    config.update(overrides)
    return EventAggregator(config)

def feed(agg, timestamps, intensity_fn, threshold=1.0, aid="a"):
    """Feed a reading per timestamp; collect opened/closed/discarded."""
    opened, closed, discarded = [], [], []
    for t in timestamps:
        o, c, d = agg.update(t, {aid: Reading(intensity_fn(t), threshold, "det")})
        opened += o
        closed += c
        discarded += d
    return opened, closed, discarded

class TestStreakMapPrune:
    def test_streak_map_prunes_stale_anomaly_ids(self):
        """Linger-eligible streaks must not accumulate forever."""
        agg = make_aggregator(
            cooldown_seconds=0.5, min_duration_seconds=0.4, suppresses={}
        )
        # Many short spikes on unique dynamic IDs.
        for i in range(50):
            t = float(i)
            aid = f"hud/spike{i}/new"
            agg.update(t, {aid: Reading(1.0, 0.5, "hud")})
            agg.update(t + 0.1, {})  # drop out immediately
        # Far past linger+cooldown for early spikes.
        agg.update(200.0, {})
        assert len(agg._streaks) < 10
