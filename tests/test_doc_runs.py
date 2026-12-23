"""Running the examples of a page reports every way in which one can fail its reader."""

from __future__ import annotations

import pytest

from _doc_runs import Reader, run_page


def _page(*blocks: str) -> str:
    return "\n".join(f"# Page\n\n```python\n{block}\n```\n" for block in blocks)


@pytest.mark.parametrize(
    ("code", "line", "problem"),
    [
        ("ready = True\nprint(missing)", 5, "NameError: name 'missing' is not defined"),
        ("raise SystemExit('no key')", 4, "SystemExit: no key"),
        ("def convert():\n    return 1", 4, "the body of this function or loop never ran"),
        ("async def fetch():\n    return 1\n\n\nfetch().close()", 4, "the body of this function or loop never ran"),
        ("value = 1\nfor row in []:\n    print(row)", 5, "the body of this function or loop never ran"),
        ("while False:\n    print('again')", 4, "the body of this function or loop never ran"),
        ("# Fragment. Needs gadget: Any\nprint(gadget)", 4, "no value to run this fragment with: gadget"),
    ],
)
def test_a_failing_example_is_reported_at_its_line(code: str, line: int, problem: str) -> None:
    assert run_page("page.md", _page(code), Reader({}, [])) == [f"page.md:{line}: {problem}"]


def test_a_request_without_an_answer_is_reported_even_when_the_example_catches_the_error() -> None:
    unanswered: list[str] = []

    def ask() -> None:
        unanswered.append("GET https://honua.example/new")
        raise LookupError

    needs = {"ask": lambda: ask}
    caught = "# Fragment. Needs ask: Any\ntry:\n    ask()\nexcept LookupError:\n    print('no answer')"
    page = _page(caught, "print('the next example')")
    assert run_page("page.md", page, Reader(needs, unanswered)) == [
        "page.md:4: the offline server has no answer for GET https://honua.example/new"
    ]


def test_every_example_runs_after_one_fails() -> None:
    problems = run_page("page.md", _page("print(first)", "print(second)"), Reader({}, []))
    assert [problem.partition(": ")[0] for problem in problems] == ["page.md:4", "page.md:10"]


def test_later_examples_use_the_names_of_earlier_ones_and_may_await() -> None:
    page = _page(
        "import asyncio\n\nvalue = 1",
        "await asyncio.sleep(0)\nfor number in [value]:\n    assert number == 1",
        "# Fragment. Needs value: int\nassert value == 2",
        "def describe():\n    'Say what this is.'\n    return describe.__doc__\n\n\nassert describe() == 'Say what this is.'",
    )
    assert run_page("page.md", page, Reader({"value": lambda: 2}, [])) == []
