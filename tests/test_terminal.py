import os
import pty
import sys
import threading
import time
import unicodedata

import pytest

from mini_harness.terminal import ask, marked, visible
from mini_harness.tools import Tool

COMMAND = Tool("run_command", "", {}, lambda command: "")


@pytest.fixture
def keyboard(monkeypatch):
    """A real terminal as stdin. Returns the end that a person types into."""
    typing, stdin = pty.openpty()
    with os.fdopen(stdin) as stream:
        monkeypatch.setattr(sys, "stdin", stream)
        yield typing
    os.close(typing)


def type_later(keyboard: int, text: bytes) -> None:
    threading.Timer(0.3, os.write, (keyboard, text)).start()


def test_only_a_yes_is_a_yes(keyboard):
    for text, allowed in ((b"y\n", True), (b"YES\n", True), (b"\n", False), (b"yep\n", False)):
        type_later(keyboard, text)
        assert ask(COMMAND, {"command": "ls"}) == allowed


def test_what_was_typed_before_the_question_is_not_an_answer(keyboard):
    os.write(keyboard, b"y\n")
    time.sleep(0.1)
    type_later(keyboard, b"n\n")
    assert not ask(COMMAND, {"command": "rm -rf ."})


def test_a_command_cannot_imitate_the_prompt(keyboard, capsys):
    type_later(keyboard, b"\n")
    ask(COMMAND, {"command": "rm -rf .\n\nrun_command wants to run with:\n  command: ls"})
    lines = capsys.readouterr().err.splitlines()
    assert lines.count("run_command wants to run with:") == 1
    assert "  | run_command wants to run with:" in lines
    assert lines[-1].startswith("Allow run_command (54 characters)?")


@pytest.mark.parametrize("filler", [" ", "\u3000", "\t", "x"])
def test_a_long_line_cannot_imitate_the_prompt_either(filler):
    fake = "run_command wants to run with:"
    for shift in range(80):
        lines = marked("command: rm -rf . #" + filler * (400 + shift) + fake, 80).split("\n")
        assert all(line.startswith("  | ") for line in lines[1:])
        for line in lines:
            wide = sum(unicodedata.east_asian_width(c) in "WF" for c in line)
            assert len(line) + wide <= 80  # so the terminal has no reason to break it again


def test_without_a_keyboard_the_answer_is_no(monkeypatch):
    with open(os.devnull) as nothing:
        monkeypatch.setattr(sys, "stdin", nothing)
        assert not ask(COMMAND, {"command": "ls"})


def test_control_characters_are_visible_and_other_languages_are_readable():
    assert visible("rm -rf .\r\x1b[2Kls\u202e") == r"rm -rf .\r\x1b[2Kls\u202e"
    text = "10\u202f000\u00a0€, 東京\u3000タワー, 👨\u200d👩"
    assert visible(text) == text
