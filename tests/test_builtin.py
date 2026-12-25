import json
import time

import pytest

from mini_harness import builtin
from mini_harness.builtin import Workspace
from mini_harness.terminal import allow_all, visible
from mini_harness.tools import MAX_RESULT, Toolbox


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "secret.txt").write_text("outside")
    (tmp_path / "work").mkdir()
    return tmp_path / "work"


@pytest.fixture
def use(folder):
    toolbox = Toolbox(Workspace(folder).tools(), allow_all)
    return lambda name, **values: toolbox.run(name, json.dumps(values))


def test_files_outside_the_folder_are_out_of_reach(folder, use):
    (folder / "link").symlink_to(folder.parent)
    (folder / "link.txt").symlink_to(folder.parent / "secret.txt")
    for path in ("../secret.txt", str(folder.parent / "secret.txt"), "link/secret.txt", "link.txt"):
        assert "outside the working folder" in use("read_file", path=path)
        assert "outside the working folder" in use("write_file", path=path, content="x")
    assert use("search", pattern="outside") == "Nothing found"
    assert (folder.parent / "secret.txt").read_text() == "outside"


def test_edit_needs_text_that_appears_exactly_once(folder, use):
    (folder / "a.txt").write_text("one\ntwo\ntwo\n")
    assert "appears 2 times" in use("edit_file", path="a.txt", old="two", new="2")
    assert "appears 0 times" in use("edit_file", path="a.txt", old="three", new="3")
    use("edit_file", path="a.txt", old="one\ntwo", new="1\n2")
    assert (folder / "a.txt").read_text() == "1\n2\ntwo\n"


def test_edit_keeps_windows_line_endings(folder, use):
    (folder / "a.txt").write_bytes(b"one\r\ntwo\r\n")
    use("edit_file", path="a.txt", old="two", new="2")
    assert (folder / "a.txt").read_bytes() == b"one\r\n2\r\n"


def test_a_long_file_can_be_read_in_parts(folder, use):
    lines = [f"line {n}\n" for n in range(1, 6001)]
    (folder / "long.txt").write_text("".join(lines))
    text, start = "", 1
    while start:
        part = use("read_file", path="long.txt", start_line=start)
        assert len(part) <= MAX_RESULT
        part, _, note = part.partition("[cut here; read on with start_line=")
        text += part
        start = int(note.split(",")[0]) if note else None
    assert text == "".join(lines)


def test_search_skips_hidden_files(folder, use):
    (folder / ".env").write_text("KEY=abc")
    (folder / "app.py").write_text("import os\nKEY = os.environ['KEY']\n")
    assert use("search", pattern="KEY") == "app.py:2: KEY = os.environ['KEY']"
    assert use("search") == "app.py"


def test_command_returns_output_and_exit_code(use):
    assert (
        use("run_command", command="echo out; echo err >&2; exit 3") == "out\nerr\n\n[exit code 3]"
    )


def test_command_ends_even_if_it_leaves_something_running(folder, use):
    start = time.monotonic()
    use("run_command", command="(sleep 1; touch late) & echo started")
    assert time.monotonic() - start < 1
    time.sleep(1.2)
    assert not (folder / "late").exists()


def test_slow_command_is_stopped(use, monkeypatch):
    monkeypatch.setattr(builtin, "COMMAND_TIMEOUT", 0.2)
    assert (
        use("run_command", command="echo before; sleep 30")
        == "before\n\n[stopped after 0.2 seconds]"
    )


def test_mistakes_of_the_model_come_back_as_text(use, folder):
    toolbox = Toolbox(Workspace(folder).tools(), allow_all)
    assert "there is no tool 'grep'" in toolbox.run("grep", "{}")
    assert "JSONDecodeError" in toolbox.run("read_file", '{"path": "a.t')
    assert "unexpected keyword argument 'file'" in use("read_file", file="a.txt")
    assert "No such file" in use("read_file", path="missing.txt")


def test_only_changes_need_approval(folder):
    asked = []
    toolbox = Toolbox(Workspace(folder).tools(), lambda tool, values: asked.append(tool.name))
    (folder / "a.txt").write_text("a")
    toolbox.run("read_file", '{"path": "a.txt"}')
    toolbox.run("search", "{}")
    assert "said no" in toolbox.run("write_file", '{"path": "a.txt", "content": "b"}')
    assert "said no" in toolbox.run("run_command", '{"command": "rm a.txt"}')
    assert asked == ["write_file", "run_command"]
    assert (folder / "a.txt").read_text() == "a"


def test_control_characters_are_visible_in_the_prompt():
    assert visible("rm -rf .\r\x1b[2Kls\u202e") == r"rm -rf .\r\x1b[2Kls\u202e"
