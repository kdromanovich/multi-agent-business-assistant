from app.graph import _heuristic_route


def test_action_route():
    assert _heuristic_route("send the report") == "action"


def test_data_route():
    assert _heuristic_route("calculate ROI") == "data"


def test_action_inside_words_is_not_a_command():
    assert _heuristic_route("Calculate transaction cost") == "data"
    assert _heuristic_route("Summarize customer satisfaction") == "document"
    assert _heuristic_route("Calculate transaction costs and send the report") == "action"
    assert _heuristic_route("Take ACTION!") == "action"
    assert _heuristic_route("Отправь документ") == "action"
