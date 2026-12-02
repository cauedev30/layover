def test_ci_must_fail():
    # Deliberately broken: proves the CI turns red on a failing test. Never merged.
    assert 1 == 2
