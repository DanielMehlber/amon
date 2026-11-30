"""Tests for GitHub-style session codenames."""

from amon.util.names import generate_session_id

def test_codenames_are_unique():
    """Asserts that generate_session_id never returns a name already in ``existing``."""
    taken = set()
    for _ in range(40):
        name = generate_session_id(existing=taken)
        assert name not in taken
        taken.add(name)
