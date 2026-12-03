from layover.agent.state import add_usage


def test_usage_reducer_sums_each_counter():
    left = {"input_tokens": 10, "output_tokens": 5, "model_ms": 100}
    right = {"input_tokens": 3, "output_tokens": 2, "model_ms": 40}

    assert add_usage(left, right) == {"input_tokens": 13, "output_tokens": 7, "model_ms": 140}


def test_usage_reducer_accepts_an_empty_start():
    update = {"input_tokens": 3, "output_tokens": 2, "model_ms": 40}

    assert add_usage({}, update) == update


def test_usage_reducer_accepts_an_empty_update():
    current = {"input_tokens": 3, "output_tokens": 2, "model_ms": 40}

    assert add_usage(current, {}) == current


def test_usage_reducer_does_not_change_its_inputs():
    left = {"input_tokens": 1, "output_tokens": 1, "model_ms": 1}
    right = {"input_tokens": 1, "output_tokens": 1, "model_ms": 1}

    add_usage(left, right)

    assert left == {"input_tokens": 1, "output_tokens": 1, "model_ms": 1}
