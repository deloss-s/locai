import pytest

from locai_server.budget import GIB, IMAGE_RESERVE, image_need, label_for, memory_budget, text_need

BUDGET = 18 * GIB


@pytest.mark.parametrize(
    ("total", "limit", "expected"),
    [
        (24 * GIB, 19069665280, 19069665280),  # MacBook Pro M5 Pro, 24 GB: the GPU limit is lower
        (24 * GIB, 20 * GIB, 18 * GIB),  # the system reserve is lower
        (24 * GIB, 18 * GIB, 18 * GIB),
        (24 * GIB, None, 18 * GIB),  # macOS did not report a limit
        (24 * GIB, 0, 18 * GIB),
        (4 * GIB, 3 * GIB, 0),  # never negative
    ],
)
def test_budget_is_the_smaller_limit(total, limit, expected):
    assert memory_budget(total, limit) == expected


@pytest.mark.parametrize(
    ("need", "in_catalog", "supported", "expected"),
    [
        (5 * GIB, True, True, "Recommended"),
        (5 * GIB, False, True, "Fits"),
        (int(13.5 * GIB), False, True, "Fits"),  # exactly 75%
        (int(13.5 * GIB) + 1, True, True, "Tight"),
        (18 * GIB, True, True, "Tight"),  # exactly the budget
        (18 * GIB + 1, True, True, "Won’t fit"),
        (1, True, False, "Unsupported"),
    ],
)
def test_labels(need, in_catalog, supported, expected):
    assert label_for(need, BUDGET, in_catalog, supported) == expected


def test_text_need_grows_with_context_until_the_window():
    layout = [[10, 1000, None], [20, 1000, 512]]
    assert text_need(100, layout, 256) == 100 + 30 * 1000 * 256
    assert text_need(100, layout, 8192) == 100 + 10 * 1000 * 8192 + 20 * 1000 * 512
    assert text_need(100, None, 8192) == 100 + GIB  # unknown layers: a cautious guess


def test_image_need_counts_only_what_is_loaded_together():
    assert image_need(20 * GIB, 1) == 20 * GIB
    assert image_need(1, 3 * GIB) == 3 * GIB + IMAGE_RESERVE
