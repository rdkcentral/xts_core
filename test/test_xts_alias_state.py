#!/usr/bin/env python3
#** *****************************************************************************
# *
# * If not stated otherwise in this file or this component's LICENSE file the
# * following copyright and licenses apply:
# *
# * Copyright 2026 RDK Management
# *
# * Licensed under the Apache License, Version 2.0 (the "License");
# * you may not use this file except in compliance with the License.
# * You may obtain a copy of the License at
# *
# *
# http://www.apache.org/licenses/LICENSE-2.0
# *
# * Unless required by applicable law or agreed to in writing, software
# * distributed under the License is distributed on an "AS IS" BASIS,
# * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# * See the License for the specific language governing permissions and
# * limitations under the License.
# *
#* ******************************************************************************

import contextlib
import io
import json
import os
import signal
import subprocess
import time
import sys
from pathlib import Path

import pytest

from xts_core import xts, xts_alias, xts_platform
from xts_core.xts import XTS

GOOD = "run:\n  hi:\n    command: echo %s\n"

#: Starting Python takes longer on Windows, so limits on a child are longer there.
SLOWER = 4 if sys.platform == "win32" else 1
#: Windows has no named pipes, umask or Unix process ids. Stopping what a check
#: started is tested there in test_xts_platform.py.
UNIX = pytest.mark.skipif(sys.platform == "win32", reason="tests something only Unix has")


@pytest.fixture
def run(monkeypatch, tmp_path, capfd):
    """Run xts against an empty home and return (code, stdout, stderr)."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("COLUMNS", "300")
    monkeypatch.setattr(xts_alias, "CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(xts_alias, "ALIAS_FILE", str(tmp_path / "aliases.json"))
    monkeypatch.setenv("XTS_NO_UPDATE_CHECK", "1")  # the update check tests turn it back on

    def _run(*args):
        monkeypatch.setattr(sys, "argv", ["xts", *map(str, args)])
        with pytest.raises(SystemExit) as result:
            XTS().run()
        out, err = capfd.readouterr()
        return result.value.code, out, err

    return _run


class Reply:
    """A stand-in for a requests response."""

    encoding = "utf-8"
    is_redirect = False

    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size=1):
        yield self.text.encode(self.encoding)

    def close(self):
        pass


@pytest.fixture
def sources(run, tmp_path):
    """Add one alias for each state a local file can be in."""
    files = {name: tmp_path / f"{name}.xts" for name in ("same", "edited", "gone")}
    for name, path in files.items():
        path.write_text(GOOD % name, encoding="utf-8")
        assert run("alias", "add", path)[0] == 0
    files["edited"].write_text(GOOD % "new", encoding="utf-8")
    files["gone"].unlink()
    return files


def no_network(*_args, **_kwargs):
    raise AssertionError("made a network call")


def test_list_marks_changed_and_missing_files_without_the_network(run, sources, monkeypatch):
    (cached := sources["same"].with_name("web.xts")).write_text(GOOD % "web", encoding="utf-8")
    xts_alias.add_alias("web", str(cached), "http://host/web.xts")
    monkeypatch.setattr(xts_alias.requests, "get", no_network)
    code, out, _ = run("alias", "list")
    assert code == 0
    assert [line.split(" ->")[0] for line in out.splitlines()] == [
        "edited (changed)", "gone (missing)", "same", "web"]


@pytest.mark.parametrize("reply, state", [
    (GOOD % "web", "up to date"),
    (GOOD % "newer", "changed"),
    (None, "unreachable"),
])
def test_list_check_reports_the_state_of_a_url(run, monkeypatch, reply, state):
    monkeypatch.setattr(xts_alias.requests, "get", lambda *_a, **_k: Reply(GOOD % "web"))
    run("alias", "add", "http://host/web.xts")

    def get(*_args, **_kwargs):
        if reply is None:
            raise xts_alias.requests.ConnectionError()
        return Reply(reply)

    monkeypatch.setattr(xts_alias.requests, "get", get)
    before = xts_alias.load_aliases()
    assert f"web ({state}) ->" in run("alias", "list", "--check")[1]
    assert xts_alias.load_aliases() == before


def test_a_changed_alias_warns_and_runs_the_copy_that_was_added(run, sources):
    code, out, err = run("edited", "run", "hi")
    assert (code, out) == (0, "edited\n")
    assert len(err.splitlines()) == 1 and "xts alias refresh edited" in err


@pytest.mark.parametrize("name", ["same", "gone"])
def test_other_aliases_run_without_a_warning(run, sources, name):
    assert run(name, "run", "hi") == (0, f"{name}\n", "")


@pytest.mark.parametrize("answer", ["", "n", EOFError()])
def test_clean_removes_nothing_without_a_yes(run, sources, monkeypatch, answer):
    def reply(_prompt=""):
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr("builtins.input", reply)
    assert run("alias", "clean")[0] == 1
    assert set(xts_alias.load_aliases()) == {"same", "edited", "gone"}


def test_clean_yes_removes_only_aliases_with_a_missing_file(run, sources, monkeypatch):
    (cached := sources["same"].with_name("web.xts")).write_text(GOOD % "web", encoding="utf-8")
    xts_alias.add_alias("web", str(cached), "http://unreachable/web.xts")
    xts_alias.add_alias("lost", "/nowhere/lost.xts", "http://host/lost.xts")
    monkeypatch.setattr(xts_alias.requests, "get", no_network)
    assert run("alias", "clean", "--yes")[0] == 0
    assert set(xts_alias.load_aliases()) == {"same", "edited", "web"}
    assert run("alias", "clean")[:2] == (0, "No aliases to clean\n")


def test_a_source_replaced_by_a_folder_is_missing(run, sources):
    sources["same"].unlink()
    sources["same"].mkdir()
    assert "same (missing) ->" in run("alias", "list")[1]
    run("alias", "clean", "--yes")
    assert "same" not in xts_alias.load_aliases()


def deny(monkeypatch, refused):
    """Make xts unable to read the files for which refused(path) is true."""
    real = xts_alias._open_regular

    def denied(path):
        if refused(str(path)):
            raise PermissionError(path)
        return real(path)

    monkeypatch.setattr(xts_alias, "_open_regular", denied)


def test_clean_keeps_an_alias_whose_file_cannot_be_read(run, sources, monkeypatch):
    deny(monkeypatch, lambda path: path == str(sources["same"]))
    assert "same (unreadable) ->" in run("alias", "list")[1]
    run("alias", "clean", "--yes")
    assert set(xts_alias.load_aliases()) == {"same", "edited"}


def test_an_unreadable_cache_folder_is_reported_not_a_crash(run, sources, monkeypatch):
    deny(monkeypatch, lambda path: path.startswith(xts_alias.CACHE_DIR))
    states = {line.split(" ->")[0] for line in run("alias", "list", "--check")[1].splitlines()}
    assert states == {"same (unreadable)", "edited (unreadable)", "gone (unreadable)"}
    run("alias", "clean", "--yes")
    assert set(xts_alias.load_aliases()) == {"same", "edited", "gone"}


def test_an_unreadable_copy_of_a_url_is_reported_by_check(run, monkeypatch):
    monkeypatch.setattr(xts_alias.requests, "get", lambda *_a, **_k: Reply(GOOD % "web"))
    run("alias", "add", "http://host/web.xts")
    deny(monkeypatch, lambda path: path.startswith(xts_alias.CACHE_DIR))
    assert "web (unreadable) ->" in run("alias", "list", "--check")[1]


@pytest.mark.parametrize("change", ["restored", "re-added", "removed"])
def test_clean_removes_only_what_it_showed_if_still_missing(run, sources, monkeypatch, change):
    def reply(_prompt=""):
        if change == "restored":
            sources["gone"].write_text(GOOD % "back", encoding="utf-8")
        elif change == "re-added":
            sources["same"].rename(sources["gone"].with_name("new.xts"))
            xts_alias.remove_alias("gone")
            run("alias", "add", sources["gone"].with_name("new.xts"), "--name", "gone")
        else:
            xts_alias.remove_alias("gone")
        return "y"

    monkeypatch.setattr("builtins.input", reply)
    code, out, _ = run("alias", "clean")
    assert code == 0 and "Removed alias" not in out
    if change != "removed":
        assert "gone" in xts_alias.load_aliases()
        assert run("gone", "run", "hi")[0] == 0


def test_remove_with_an_expected_entry_leaves_a_changed_one(run, sources):
    shown = xts_alias.load_aliases()["gone"]
    run("alias", "add", sources["same"], "--name", "gone")
    assert xts_alias.remove_alias("gone", expected=shown) is False
    assert run("gone", "run", "hi")[:2] == (0, "same\n")


def test_removing_one_of_two_names_for_a_file_keeps_the_other_working(run, sources):
    run("alias", "add", sources["same"], "--name", "twin")
    assert run("alias", "remove", "twin")[0] == 0
    assert run("same", "run", "hi")[:2] == (0, "same\n")


CHECKED = "check:\n  command: |\n    %s\nrun:\n  hi:\n    command: echo hi\n"


DAY0 = 10 * xts_alias.CHECK_INTERVAL


@pytest.fixture
def checking(monkeypatch):
    """Turn the daily update check back on."""
    monkeypatch.delenv("XTS_NO_UPDATE_CHECK")


def add_checked(run, tmp_path, command, name="core"):
    path = tmp_path / f"{name}.xts"
    path.write_text(CHECKED % command, encoding="utf-8")
    assert run("alias", "add", path, "--name", name)[0] == 0
    return path


def notice(now):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        xts_alias.update_notice(now=now)
    return err.getvalue()


def test_daily_scan_reports_a_changed_file_once_a_day(run, tmp_path, checking):
    path = add_checked(run, tmp_path, "true")
    path.write_text(CHECKED % "echo edited", encoding="utf-8")
    assert "core: its file has changed. Run: xts alias refresh core" in notice(DAY0)
    with open(xts_alias._update_check_path()) as f:
        assert json.load(f) == {"time": DAY0}
    assert notice(DAY0 + 60) == ""
    assert "core: its file has changed" in notice(DAY0 + xts_alias.CHECK_INTERVAL)


def test_daily_scan_runs_no_code_from_an_alias(run, tmp_path, checking):
    mark = tmp_path / "ran"
    add_checked(run, tmp_path, f"touch {mark}; echo moved")
    (tmp_path / "update_check.json").unlink(missing_ok=True)
    code, _, err = run("core", "run", "hi")
    assert code in (0, None)
    assert not mark.exists() and "moved" not in err


def test_daily_scan_fetches_no_sources(run, tmp_path, checking, monkeypatch):
    add_with_sources(run, tmp_path, SKILL)
    attempted = []
    monkeypatch.setattr(xts_alias.requests, "get", lambda *a, **k: attempted.append(a))
    assert notice(DAY0) == ""
    assert attempted == []


def test_daily_scan_stops_at_its_budget(run, tmp_path, checking, monkeypatch):
    for name in ("a", "b", "c"):
        (cached := tmp_path / f"{name}.xts").write_text(GOOD % name, encoding="utf-8")
        xts_alias.add_alias(name, str(cached), f"http://host/{name}.xts")
    asked = []

    def slow(info, timeout):
        asked.append((info["source"], timeout))
        clock[0] += 4
        return "unreachable"

    clock = [0.0]
    monkeypatch.setattr(xts_alias.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(xts_alias, "_bounded_url_state", slow)
    assert xts_alias.updates_needed(budget=6) == []
    assert [u for u, _ in asked] == ["http://host/a.xts", "http://host/b.xts"]
    assert all(t <= xts_alias.URL_TIMEOUT for _, t in asked)


def test_alias_list_never_waits_on_the_daily_scan(run, tmp_path, checking, monkeypatch):
    (cached := tmp_path / "web.xts").write_text(GOOD % "web", encoding="utf-8")
    xts_alias.add_alias("web", str(cached), "http://host/web.xts")
    (tmp_path / "update_check.json").unlink(missing_ok=True)
    monkeypatch.setattr(xts_alias.requests, "get", no_network)
    assert run("alias", "list")[0] == 0
    assert not (tmp_path / "update_check.json").exists()


@pytest.mark.parametrize("stamp", ['{"time": null}', '{"time": "x"}', '{"time": true}', '[]', 'nope'])
def test_a_bad_stamp_counts_as_a_missed_check(run, tmp_path, checking, monkeypatch, stamp):
    (tmp_path / "update_check.json").write_text(stamp, encoding="utf-8")
    monkeypatch.setattr(xts_alias, "updates_needed", lambda: ["core: moved"])
    assert "core: moved" in notice(DAY0)


def test_only_one_process_scans_at_a_time(run, tmp_path, checking, monkeypatch):
    monkeypatch.setattr(xts_alias, "updates_needed", lambda: ["core: moved"])
    with open(xts_alias._update_check_path() + ".lock", "a") as held:
        xts_platform.lock(held)
        assert notice(DAY0) == ""
    assert "core: moved" in notice(DAY0)


def test_a_failed_scan_writes_nothing_to_stdout(run, tmp_path, checking, monkeypatch, capfd):
    monkeypatch.setenv("XTS_DEBUG", "1")
    monkeypatch.setattr(xts_alias, "updates_needed", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    xts_alias.update_notice(now=DAY0)
    out, err = capfd.readouterr()
    assert out == "" and "boom" in err


def test_unreachable_url_is_not_reported_as_changed(run, tmp_path, checking, monkeypatch):
    (cached := tmp_path / "web.xts").write_text(GOOD % "web", encoding="utf-8")
    xts_alias.add_alias("web", str(cached), "http://host/web.xts")

    def offline(*_a, **_k):
        raise xts_alias.requests.ConnectionError("offline")

    monkeypatch.setattr(xts_alias, "_bounded_url_state", lambda info, timeout: "unreachable")
    assert xts_alias.updates_needed() == []


def test_changed_url_alias_reported_by_daily_check(run, tmp_path, checking, monkeypatch):
    (cached := tmp_path / "web.xts").write_text(GOOD % "web", encoding="utf-8")
    xts_alias.add_alias("web", str(cached), "http://host/web.xts")
    monkeypatch.setattr(xts_alias, "_bounded_url_state", lambda info, timeout: "changed")
    assert xts_alias.updates_needed() == ["web: its file has changed. Run: xts alias refresh web"]


def test_update_check_can_be_turned_off(run, tmp_path):
    add_checked(run, tmp_path, "echo moved")
    (tmp_path / "update_check.json").unlink(missing_ok=True)
    assert run("core", "run", "hi")[2] == ""
    assert not (tmp_path / "update_check.json").exists()


def test_update_check_never_changes_exit_code(run, tmp_path, checking, monkeypatch):
    add_checked(run, tmp_path, "echo moved")
    (tmp_path / "update_check.json").unlink(missing_ok=True)
    monkeypatch.setattr(xts_alias, "updates_needed", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    code, _, err = run("core", "run", "hi")
    assert code in (0, None)
    assert "boom" not in err


def test_list_check_shows_alias_check_lines(run, tmp_path):
    add_checked(run, tmp_path, "echo 'ut-raft has moved'")
    code, out, _ = run("alias", "list", "--check")
    assert code == 0
    assert "ut-raft has moved" in out


def test_check_command_runs_by_hand_too(run, tmp_path):
    add_checked(run, tmp_path, "echo by-hand")
    code, out, _ = run("core", "check")
    assert "by-hand" in out


LISTED = "check:\n  command:\n    - %s\n    - %s\nrun:\n  hi:\n    command: echo hi\n"


def test_list_check_runs_a_command_list_as_xts_does(run, tmp_path):
    path = tmp_path / "core.xts"
    path.write_text(LISTED % ("exit 3", "echo should-not-run"), encoding="utf-8")
    assert run("alias", "add", path, "--name", "core")[0] == 0
    assert xts_alias.run_alias_check("core", xts_alias.load_aliases()["core"]) == []
    path.write_text(LISTED % ("echo one", "echo two"), encoding="utf-8")
    assert run("alias", "refresh", "core")[0] == 0
    assert xts_alias.run_alias_check("core", xts_alias.load_aliases()["core"]) == ["one", "two"]


def test_failing_or_slow_check_stays_quiet(run, tmp_path, monkeypatch):
    add_checked(run, tmp_path, "echo offline; exit 2", name="broken")
    add_checked(run, tmp_path, "sleep 5; echo late", name="slow")
    monkeypatch.setattr(xts_alias, "CHECK_TIMEOUT", 3)
    code, out, _ = run("alias", "list", "--check")
    assert code == 0
    assert "offline" not in out and "late" not in out


@UNIX
def test_a_timed_out_check_leaves_nothing_running(run, tmp_path, monkeypatch):
    pid_file = tmp_path / "pid"
    add_checked(run, tmp_path, f"sleep 60 & echo $! > {pid_file}; wait")
    monkeypatch.setattr(xts_alias, "CHECK_TIMEOUT", 3)
    assert xts_alias.run_alias_check("core", xts_alias.load_aliases()["core"]) == []
    pid = int(pid_file.read_text())
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        proc_stat = Path(f"/proc/{pid}/stat")
        try:
            if proc_stat.read_text().rsplit(")", 1)[1].split()[0] == "Z":
                break
        except FileNotFoundError:
            if sys.platform.startswith("linux"):
                break
        time.sleep(0.1)
    else:
        os.kill(pid, 9)
        pytest.fail("the check's background process was left running")


def test_a_check_that_prints_bytes_that_are_not_text_stays_quiet(run, tmp_path):
    add_checked(run, tmp_path, "printf 'moved \\377\\n'")
    assert xts_alias.run_alias_check("core", xts_alias.load_aliases()["core"]) == []


class Web:
    """A stand-in web: {url: body}; a missing URL is unreachable."""

    def __init__(self, pages):
        self.pages = pages
        self.fetched = []

    def get(self, url, timeout=None, allow_redirects=True):
        self.fetched.append(url)
        if url not in self.pages:
            raise xts_alias.requests.ConnectionError(url)
        reply = Reply(self.pages[url])
        reply.content = self.pages[url].encode("utf-8")
        reply.status_code = 200
        return reply


SKILL = "https://raw.githubusercontent.com/o/r/develop/skills/xts/SKILL.md"
CHILD = "https://raw.githubusercontent.com/o/r/develop/child.xts"
WITH_SOURCES = "sources:\n%s\nrun:\n  hi:\n    command: echo hi\n"


def add_with_sources(run, tmp_path, *urls, name="tree"):
    path = tmp_path / f"{name}.xts"
    path.write_text(WITH_SOURCES % "\n".join(f"  - {u}" for u in urls), encoding="utf-8")
    assert run("alias", "add", path, "--name", name)[0] == 0
    return path


def tree_state():
    return xts_alias.sources_state("tree", xts_alias.load_aliases()["tree"])


def test_adding_an_alias_fetches_none_of_its_sources(run, tmp_path, monkeypatch):
    monkeypatch.setattr(xts_alias.requests, "get", no_network)
    add_with_sources(run, tmp_path, SKILL)
    assert "sources" not in xts_alias.load_aliases()["tree"]


def test_first_check_records_sources_then_reports_changes_until_refresh(run, tmp_path, monkeypatch):
    web = Web({SKILL: "v1"})
    monkeypatch.setattr(xts_alias.requests, "get", web.get)
    add_with_sources(run, tmp_path, SKILL)
    assert tree_state() == {}
    assert list(xts_alias.load_aliases()["tree"]["sources"]) == [SKILL]
    web.pages[SKILL] = "v2"
    assert tree_state() == {SKILL: "changed"}
    assert tree_state() == {SKILL: "changed"}
    assert run("alias", "refresh", "tree")[0] == 0
    assert tree_state() == {}


def test_a_source_unreachable_at_first_is_a_baseline_when_it_comes_back(run, tmp_path, monkeypatch):
    web = Web({})
    monkeypatch.setattr(xts_alias.requests, "get", web.get)
    add_with_sources(run, tmp_path, SKILL)
    assert tree_state() == {SKILL: "unreachable"}
    web.pages[SKILL] = "v1"
    assert tree_state() == {}
    del web.pages[SKILL]
    assert tree_state() == {SKILL: "unreachable"}
    web.pages[SKILL] = "v1"
    assert tree_state() == {}


def test_a_source_that_redirects_is_not_followed(run, tmp_path, monkeypatch):
    def redirect(url, timeout=None, allow_redirects=True):
        assert allow_redirects is False
        reply = Reply("")
        reply.status_code, reply.content = 302, b""
        return reply

    monkeypatch.setattr(xts_alias.requests, "get", redirect)
    add_with_sources(run, tmp_path, SKILL)
    assert tree_state() == {SKILL: "unreachable"}


def test_xts_source_followed_into_its_own_sources(run, tmp_path, monkeypatch):
    web = Web({CHILD: WITH_SOURCES % f"  - {SKILL}", SKILL: "v1"})
    monkeypatch.setattr(xts_alias.requests, "get", web.get)
    add_with_sources(run, tmp_path, CHILD)
    assert tree_state() == {}
    assert set(xts_alias.load_aliases()["tree"]["sources"]) == {CHILD, SKILL}
    web.pages[SKILL] = "v2"
    assert tree_state() == {SKILL: "changed"}


def test_source_tree_cycle_fetched_once(run, tmp_path, monkeypatch):
    web = Web({CHILD: WITH_SOURCES % f"  - {CHILD}"})
    monkeypatch.setattr(xts_alias.requests, "get", web.get)
    add_with_sources(run, tmp_path, CHILD)
    tree_state()
    assert web.fetched.count(CHILD) == 1


def test_source_tree_depth_is_limited(run, tmp_path, monkeypatch):
    chain = [f"https://host/{i}.xts" for i in range(10)]
    pages = {url: WITH_SOURCES % f"  - {chain[i + 1]}" for i, url in enumerate(chain[:-1])}
    pages[chain[-1]] = "run:\n  hi:\n    command: echo hi\n"
    monkeypatch.setattr(xts_alias.requests, "get", Web(pages).get)
    add_with_sources(run, tmp_path, chain[0])
    tree_state()
    assert len(xts_alias.load_aliases()["tree"]["sources"]) == xts_alias.MAX_SOURCE_DEPTH


def test_unreachable_source_shown_by_list_check(run, tmp_path, monkeypatch):
    monkeypatch.setattr(xts_alias.requests, "get", Web({}).get)
    add_with_sources(run, tmp_path, SKILL)
    code, out, _ = run("alias", "list", "--check")
    assert f"{SKILL} (unreachable)" in out


def test_writers_hold_the_alias_lock(run, tmp_path, monkeypatch):
    held = []
    real = xts_alias.save_aliases
    monkeypatch.setattr(xts_alias, "save_aliases", lambda a: (held.append(xts_alias._lock_depth > 0), real(a)))
    (cached := tmp_path / "w.xts").write_text(GOOD % "w", encoding="utf-8")
    xts_alias.add_alias("w", str(cached), str(cached))
    xts_alias.remove_alias("w")
    assert held == [True, True]


@pytest.mark.parametrize("url", ["not-a-url", "https://:443/file", "https://host:invalid/file",
                                  "http://host:65536/file"])
def test_validate_rejects_sources_that_are_not_urls(run, tmp_path, url):
    bad = tmp_path / "bad.xts"
    bad.write_text(WITH_SOURCES % f"  - {url}", encoding="utf-8")
    code, out, _ = run("validate", bad)
    assert code == 1
    assert "expected a list of URLs" in out


def test_source_discovery_skips_invalid_url_hosts_and_ports():
    text = WITH_SOURCES % "\n".join(
        ["  - https://:443/file", "  - https://host:invalid/file", f"  - {SKILL}"])
    assert xts_alias._declared_sources(text) == [SKILL]


def test_source_checks_merge_concurrent_baselines(run, tmp_path, monkeypatch):
    add_with_sources(run, tmp_path, SKILL, CHILD)
    entry = xts_alias.load_aliases()["tree"]
    def snapshot(_):
        aliases = xts_alias.load_aliases()
        aliases["tree"]["sources"] = {SKILL: "first"}
        xts_alias.save_aliases(aliases)
        return {CHILD: "second"}
    monkeypatch.setattr(xts_alias, "snapshot_sources", snapshot)
    xts_alias.sources_state("tree", entry)
    assert xts_alias.load_aliases()["tree"]["sources"] == {SKILL: "first", CHILD: "second"}


def test_clean_removes_still_missing_alias_after_baseline_update(run, sources, monkeypatch):
    def reply(_prompt):
        aliases = xts_alias.load_aliases()
        aliases["gone"]["sources"] = {SKILL: "hash"}
        xts_alias.save_aliases(aliases)
        return "y"
    monkeypatch.setattr("builtins.input", reply)
    assert run("alias", "clean")[0] == 0
    assert "gone" not in xts_alias.load_aliases()


def test_failed_registry_write_preserves_previous_cached_file(run, sources, monkeypatch):
    cached = Path(xts_alias.load_aliases()["same"]["cached_path"])
    before = cached.read_bytes()
    sources["same"].write_text(GOOD % "new", encoding="utf-8")
    monkeypatch.setattr(xts_alias, "save_aliases", lambda _: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        xts_alias.refresh_alias("same")
    assert cached.read_bytes() == before


def test_failed_cache_replacement_leaves_no_backup(run, sources, monkeypatch):
    cached = Path(xts_alias.load_aliases()["same"]["cached_path"])
    replace = os.replace
    def fail_stage(src, dst):
        if Path(src).name.startswith(".stage-"):
            raise OSError("disk error")
        return replace(src, dst)
    monkeypatch.setattr(xts_alias.os, "replace", fail_stage)
    with pytest.raises(OSError):
        xts_alias.refresh_alias("same")
    assert cached.read_text() == GOOD % "same"
    assert not list(cached.parent.glob(".backup-*"))


def test_refresh_shared_cache_invalidates_other_alias_baselines(run, sources):
    run("alias", "add", sources["same"], "--name", "twin")
    aliases = xts_alias.load_aliases()
    aliases["same"]["sources"] = {SKILL: "old"}
    xts_alias.save_aliases(aliases)
    before = aliases["same"]["revision"]
    sources["same"].write_text(GOOD % "new", encoding="utf-8")
    xts_alias.refresh_alias("twin")
    entry = xts_alias.load_aliases()["same"]
    assert entry["revision"] != before and "sources" not in entry


def test_urls_with_same_basename_have_distinct_cached_copies(run, monkeypatch):
    monkeypatch.setattr(xts_alias.requests, "get", lambda url, **_: Reply(GOOD % url))
    for name in ("one", "two"):
        assert run("alias", "add", f"https://{name}/same.xts", "--name", name)[0] == 0
    aliases = xts_alias.load_aliases()
    assert aliases["one"]["cached_path"] != aliases["two"]["cached_path"]
    assert "https://one/" in Path(aliases["one"]["cached_path"]).read_text()


def test_legacy_shared_url_cache_does_not_run_ambiguous_checks(run, tmp_path, monkeypatch):
    cached = tmp_path / "shared.xts"
    cached.write_text(CHECKED % "echo wrong-source", encoding="utf-8")
    xts_alias.add_alias("one", str(cached), "https://one/shared.xts")
    xts_alias.add_alias("two", str(cached), "https://two/shared.xts")
    monkeypatch.setattr(xts_alias.requests, "get", lambda *a, **k: (_ for _ in ()).throw(
        xts_alias.requests.ConnectionError()))
    code, out, _ = run("alias", "list", "--check")
    assert code == 0 and "wrong-source" not in out
    assert "refresh" in out


def test_check_runs_listed_snapshot_after_alias_is_replaced(run, tmp_path, monkeypatch):
    add_checked(run, tmp_path, "echo original")
    entry = xts_alias.load_aliases()["core"]
    add_checked(run, tmp_path, "echo replacement", name="replacement")
    replacement = xts_alias.load_aliases()["replacement"]
    popen = xts_alias.subprocess.Popen
    def replace_before_spawn(*args, **kwargs):
        xts_alias.add_alias("core", replacement["cached_path"], replacement["source"])
        return popen(*args, **kwargs)
    monkeypatch.setattr(xts_alias.subprocess, "Popen", replace_before_spawn)
    assert xts_alias.run_alias_check("core", entry) == ["original"]


def test_frozen_check_invokes_executable_directly(run, tmp_path, monkeypatch):
    add_checked(run, tmp_path, "echo original")
    commands = []
    class Process:
        returncode = 0
        def communicate(self, timeout):
            return b"original\n", b""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(xts_platform, "group", lambda args, **kwargs: contextlib.nullcontext(
        (commands.append(args), (Process(), None))[1]))
    assert xts_alias.run_alias_check("core", xts_alias.load_aliases()["core"]) == ["original"]
    assert commands[0][1:3] == ["--_xts-check-snapshot", "core"]


def test_check_with_unavailable_temporary_directory_stays_quiet(run, tmp_path, monkeypatch):
    add_checked(run, tmp_path, "echo original")
    entry = xts_alias.load_aliases()["core"]
    monkeypatch.setattr(xts_alias.tempfile, "mkstemp",
                        lambda **kwargs: (_ for _ in ()).throw(OSError("disk full")))
    assert xts_alias.run_alias_check("core", entry) == []


@pytest.mark.parametrize("debug", [False, True])
def test_failed_stderr_write_does_not_stop_notice_or_alias(run, sources, checking, monkeypatch, debug):
    class BrokenStderr(io.StringIO):
        def write(self, text):
            raise OSError("closed")
        def flush(self):
            raise OSError("closed")
    monkeypatch.setattr(sys, "stderr", BrokenStderr())
    if debug:
        monkeypatch.setenv("XTS_DEBUG", "1")
        monkeypatch.setattr(xts_alias, "updates_needed", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    else:
        monkeypatch.setattr(xts_alias, "updates_needed", lambda: ["changed"])
    xts_alias.update_notice(now=DAY0)
    assert run("edited", "run", "hi")[:2] == (0, "edited\n")


def test_failed_notice_keeps_stderr_available_for_later_errors(monkeypatch):
    import argparse
    class RejectOnce(io.StringIO):
        def __init__(self):
            super().__init__()
            self.reject = True
        def write(self, text):
            if self.reject:
                self.reject = False
                raise OSError("temporary failure")
            return super().write(text)
    stream = RejectOnce()
    monkeypatch.setattr(sys, "stderr", stream)
    xts_alias.utils.stderr_notice("optional notice")
    with pytest.raises(SystemExit) as result:
        argparse.ArgumentParser(prog="xts").error("bad argument")
    assert result.value.code == 2
    assert "bad argument" in stream.getvalue()


def test_daily_url_child_receives_only_needed_values_via_stdin(monkeypatch):
    calls = {}
    class Process:
        returncode = 0
        def communicate(self, input=None, timeout=None):
            calls["input"] = input
            return b"changed\n", b""
    def popen(args, **kwargs):
        calls["args"] = args
        calls["stdin"] = kwargs["stdin"]
        return Process()
    monkeypatch.setattr(xts_alias.subprocess, "Popen", popen)
    info = {"source": "https://host/file?token=secret", "cached_path": "/cache/file.xts",
            "sources": {"https://dependency/?token=other-secret": "hash"}}
    assert xts_alias._bounded_url_state(info, 1) == "changed"
    assert "secret" not in repr(calls["args"])
    assert calls["stdin"] == subprocess.PIPE
    assert json.loads(calls["input"]) == {"source": info["source"], "cached_path": info["cached_path"]}


@pytest.mark.parametrize("kind", ["local", "url"])
@pytest.mark.parametrize("change", ["removed", "re-added"])
def test_refresh_does_not_restore_or_replace_a_concurrently_changed_alias(
        run, tmp_path, monkeypatch, kind, change):
    if kind == "url":
        monkeypatch.setattr(xts_alias.requests, "get", lambda *a, **k: Reply(GOOD % "old"))
        assert run("alias", "add", "https://host/original.xts", "--name", "victim")[0] == 0
        method = "fetch_url_to_cache"
    else:
        source = tmp_path / "original.xts"
        source.write_text(GOOD % "old")
        assert run("alias", "add", source, "--name", "victim")[0] == 0
        method = "cache_local_file_to_cache"
    original = xts_alias.load_aliases()["victim"]
    xts_alias.add_alias("twin", original["cached_path"], original["source"])
    replacement = tmp_path / "replacement.xts"
    replacement.write_text(GOOD % "replacement")
    stage = getattr(xts_alias, method)
    def changed_during_stage(value):
        result = stage(value)
        xts_alias.remove_alias("victim")
        if change == "re-added":
            xts_alias.add_alias("victim", str(replacement), str(replacement))
        return result
    monkeypatch.setattr(xts_alias, method, changed_during_stage)
    with pytest.raises(ValueError):
        xts_alias.refresh_alias("victim")
    aliases = xts_alias.load_aliases()
    assert ("victim" in aliases) == (change == "re-added")
    if change == "re-added":
        assert aliases["victim"]["cached_path"] == str(replacement)
    assert Path(original["cached_path"]).read_text() == GOOD % "old"
    assert not list(Path(xts_alias.CACHE_DIR).glob(".stage-*"))


def test_runner_waits_for_failed_cache_commit_and_runs_old_copy(run, sources):
    sources["same"].write_text(GOOD % "new")
    env = dict(os.environ, XTS_NO_UPDATE_CHECK="1")
    registry, cache = xts_alias.ALIAS_FILE, xts_alias.CACHE_DIR
    writer_code = (
        "import sys\nfrom xts_core import xts_alias as a\n"
        "a.ALIAS_FILE,a.CACHE_DIR=sys.argv[1:3]\n"
        "def fail(_):\n print('ready',flush=True)\n sys.stdin.readline()\n raise OSError('disk full')\n"
        "a.save_aliases=fail\n"
        "try: a.refresh_alias('same')\nexcept OSError: pass\n")
    runner_code = (
        "import sys\nfrom xts_core import xts_alias as a\n"
        "a.ALIAS_FILE,a.CACHE_DIR=sys.argv[1:3]\n"
        "from xts_core.xts import XTS\n"
        "sys.argv=['xts','same','run','hi']\nXTS().run()\n")
    writer = subprocess.Popen([sys.executable, "-c", writer_code, registry, cache],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, env=env)
    runner = None
    try:
        assert writer.stdout.readline().strip() == "ready"
        runner = subprocess.Popen([sys.executable, "-c", runner_code, registry, cache],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        with pytest.raises(subprocess.TimeoutExpired):
            runner.wait(timeout=0.5)
        writer.communicate("\n", timeout=5)
        out, _ = runner.communicate(timeout=5)
        assert runner.returncode == 0 and out == "same\n"
    finally:
        if writer.poll() is None:
            writer.kill()
            writer.communicate()
        if runner is not None and runner.poll() is None:
            runner.kill()
            runner.communicate()


def test_validate_accepts_sources(run, tmp_path):
    good = tmp_path / "good.xts"
    good.write_text(WITH_SOURCES % f"  - {SKILL}", encoding="utf-8")
    assert run("validate", good)[0] == 0


@pytest.mark.parametrize("body", [b"run: \xff\xfe", b"when: 2026-13-45\n"])
def test_broken_file_never_crashes_add_check_or_sources(run, tmp_path, checking, body):
    path = tmp_path / "broken.xts"
    path.write_bytes(body)
    info = {"cached_path": str(path), "source": str(path)}
    xts_alias.add_alias("broken", str(path), str(path))
    assert "sources" not in xts_alias.load_aliases()["broken"]
    assert xts_alias.run_alias_check("broken", info) == []
    assert xts_alias.sources_state("broken", info) == {}


def racing(monkeypatch, other_writer):
    """Run other_writer, as another xts would, just before this one takes the alias lock."""
    real, raced = xts_alias.alias_lock, []

    @contextlib.contextmanager
    def lock():
        if not raced and xts_alias._lock_depth == 0:
            raced.append(True)
            other_writer()
        with real():
            yield

    monkeypatch.setattr(xts_alias, "alias_lock", lock)
    return raced


def test_migrating_an_old_registry_keeps_a_change_made_meanwhile(run, tmp_path, monkeypatch):
    registry = tmp_path / "aliases.json"
    registry.write_text(json.dumps({"old": "/x/old.xts"}), encoding="utf-8")
    added = {"old": "/x/old.xts", "new": {"cached_path": "/x/new.xts", "source": "/x/new.xts"}}
    racing(monkeypatch, lambda: registry.write_text(json.dumps(added), encoding="utf-8"))
    xts_alias.load_aliases()
    saved = json.loads(registry.read_text(encoding="utf-8"))
    assert saved == {"old": {"cached_path": "/x/old.xts", "source": "/x/old.xts"}, "new": added["new"]}


def test_removing_a_twin_while_another_name_is_added_keeps_the_new_copy(run, tmp_path, monkeypatch):
    path = tmp_path / "shared.xts"
    path.write_text(GOOD % "v1", encoding="utf-8")
    assert run("alias", "add", path, "--name", "old")[0] == 0
    path.write_text(GOOD % "v2", encoding="utf-8")
    raced = racing(monkeypatch, lambda: xts_alias.remove_alias("old"))
    xts_alias.add_alias_from_input(str(path), "new")
    assert raced
    cached = Path(xts_alias.load_aliases()["new"]["cached_path"])
    assert cached.read_text(encoding="utf-8") == GOOD % "v2"
    assert not list(cached.parent.glob(".stage-*"))


def test_an_alias_removed_while_starting_still_runs_its_copy(run, sources, monkeypatch):
    edited = xts_alias.load_aliases()["edited"]
    xts_alias.add_alias("twin", edited["cached_path"], edited["source"])  # keeps the cached copy
    real = xts_alias.resolve_alias_to_xts_path

    def resolve_then_removed(name, *args):
        path = real(name, *args)
        xts_alias.remove_alias(name)  # by another xts, before the change check
        return path

    monkeypatch.setattr(xts_alias, "resolve_alias_to_xts_path", resolve_then_removed)
    code, out, err = run("edited", "run", "hi")
    assert (code, out) == (0, "edited\n")
    assert "xts alias refresh edited" in err


def test_a_check_started_before_a_refresh_saves_no_baseline(run, tmp_path, monkeypatch):
    monkeypatch.setattr(xts_alias.requests, "get", Web({SKILL: "v1"}).get)
    add_with_sources(run, tmp_path, SKILL)
    before = xts_alias.load_aliases()["tree"]
    real = xts_alias.snapshot_sources

    def refreshed_meanwhile(text):
        found = real(text)
        xts_alias.refresh_alias("tree")  # same path, same source, no fingerprints yet
        return found

    monkeypatch.setattr(xts_alias, "snapshot_sources", refreshed_meanwhile)
    xts_alias.sources_state("tree", before)
    assert "sources" not in xts_alias.load_aliases()["tree"]


class Hung(Exception):
    pass


@contextlib.contextmanager
def deadline(seconds):
    """Fail, instead of hanging the run, if the block takes too long."""
    def expired(*_args):
        raise Hung()  # not TimeoutError: xts catches OSError
    previous = signal.signal(signal.SIGALRM, expired)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


@UNIX
@pytest.mark.parametrize("which", ["source", "cached_path"])
def test_a_named_pipe_in_place_of_a_file_never_hangs(run, sources, which):
    info = xts_alias.load_aliases()["same"]
    pipe = Path(info[which])
    pipe.unlink()
    os.mkfifo(pipe)
    with deadline(5):
        assert xts_alias.alias_state(info) == "unreadable"
        code, out, _ = run("alias", "list")
        assert code == 0 and "same (unreadable)" in out
        assert run("alias", "clean", "--yes")[0] == 0
        assert xts_alias.run_alias_check("same", info) == []
        assert xts_alias.sources_state("same", info) == {}
    assert "same" in xts_alias.load_aliases()


@UNIX
def test_running_an_alias_with_a_named_pipe_in_its_cache_fails_promptly(run, sources):
    pipe = Path(xts_alias.load_aliases()["same"]["cached_path"])
    pipe.unlink()
    os.mkfifo(pipe)
    with deadline(5):
        code, out, err = run("same", "run", "hi")
    assert code != 0
    assert "Could not read xts config" in out + err


def test_the_check_never_imports_xts_core_from_the_working_folder(run, tmp_path, monkeypatch):
    add_checked(run, tmp_path, "echo 'ut-raft has moved'")
    mark = tmp_path / "imported"
    (tmp_path / "xts_core").mkdir()
    (tmp_path / "xts_core" / "__init__.py").write_text(f"open({str(mark)!r}, 'w').close()\n")
    monkeypatch.chdir(tmp_path)
    assert xts_alias.run_alias_check("core", xts_alias.load_aliases()["core"]) == ["ut-raft has moved"]
    assert not mark.exists()


@UNIX
@pytest.mark.parametrize("interrupts", [signal.default_int_handler, signal.SIG_IGN],
                         ids=["terminal", "background"])
def test_a_timed_out_check_with_a_timeout_of_its_own_leaves_nothing_running(run, tmp_path, monkeypatch,
                                                                            request, interrupts):
    before = signal.signal(signal.SIGINT, interrupts)
    request.addfinalizer(lambda: signal.signal(signal.SIGINT, before))
    pid_file = tmp_path / "pid"
    path = tmp_path / "core.xts"
    # its own timeout puts the command in a process group yaml_runner supervises
    path.write_text("check:\n  timeout: 120\n  command: |\n"
                    f"    sleep 60 & echo $! > {pid_file}; wait\n"
                    "run:\n  hi:\n    command: echo hi\n", encoding="utf-8")
    assert run("alias", "add", path, "--name", "core")[0] == 0
    monkeypatch.setattr(xts_alias, "CHECK_TIMEOUT", 3)
    assert xts_alias.run_alias_check("core", xts_alias.load_aliases()["core"]) == []
    pid = int(pid_file.read_text())
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        try:
            if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                break
        except FileNotFoundError:
            if sys.platform.startswith("linux"):
                break
        time.sleep(0.1)
    else:
        os.kill(pid, 9)
        pytest.fail("the supervised check's process was left running")


def test_a_timed_out_check_returns_while_a_detached_child_holds_its_output(run, tmp_path, monkeypatch):
    pid_file = tmp_path / "pid"
    # a service in a session of its own, writing to xts's own stdout
    add_checked(run, tmp_path,
                f"setsid sh -c 'echo $$ > {pid_file}; exec sleep 30' > /proc/$PPID/fd/1 & sleep 60")
    monkeypatch.setattr(xts_alias, "CHECK_TIMEOUT", 2)
    started = time.monotonic()
    try:
        assert xts_alias.run_alias_check("core", xts_alias.load_aliases()["core"]) == []
        assert time.monotonic() - started < 15
    finally:
        with contextlib.suppress(ValueError, OSError):
            os.kill(int(pid_file.read_text()), 9)


def test_list_shows_brackets_in_paths_and_check_output_as_written(run, tmp_path):
    folder = tmp_path / "[v1]"
    folder.mkdir()
    add_checked(run, folder, "echo 'pin [bold]x[/bold] and [/x]'")
    code, out, _ = run("alias", "list", "--check")
    assert code == 0
    assert f"core (up to date) -> {folder / 'core.xts'}" in out
    assert "pin [bold]x[/bold] and [/x]" in out


def test_nothing_reaches_stdout_when_stderr_is_closed(run, sources, checking, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "stderr", None)
    code, out, _ = run("edited", "run", "hi")
    assert (code, out) == (0, "edited\n")
    assert not (tmp_path / "update_check.json").exists()  # the notice waits for a run that can show it


class Trickle:
    """A response that keeps sending a byte at a time for 5 seconds."""

    encoding = "utf-8"
    is_redirect = False

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size=1):
        for _ in range(100):
            time.sleep(0.05)
            yield b"x"

    @property
    def text(self):
        return b"".join(self.iter_content()).decode()

    def close(self):
        pass


def test_daily_scan_stops_a_download_that_keeps_sending(run, tmp_path, checking, monkeypatch):
    (cached := tmp_path / "web.xts").write_text(GOOD % "web", encoding="utf-8")
    xts_alias.add_alias("web", str(cached), "http://host/web.xts")
    monkeypatch.setattr(xts_alias.requests, "get", lambda *_a, **_k: Trickle())
    started = time.monotonic()
    info = xts_alias.load_aliases()["web"]
    assert xts_alias.alias_state(info, check_url=True, deadline=started + 1) == "unreachable"
    assert time.monotonic() - started < 3


@pytest.mark.parametrize("per_url,budget", [(0.75 * SLOWER, 3 * SLOWER), (3 * SLOWER, 0.75 * SLOWER)],
                         ids=["url", "budget"])
def test_daily_scan_interrupts_a_slow_unfilled_http_read(run, tmp_path, monkeypatch, per_url, budget):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    received = threading.Event()
    class SlowResponse(BaseHTTPRequestHandler):
        def do_GET(self):
            received.set()
            self.send_response(200)
            self.end_headers()
            try:
                for _ in range(50 * SLOWER):
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.05)
            except (BrokenPipeError, ConnectionResetError):
                pass
        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowResponse)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        cached = tmp_path / "web.xts"
        cached.write_text(GOOD % "web")
        xts_alias.add_alias("web", str(cached), f"http://127.0.0.1:{server.server_port}/web.xts")
        monkeypatch.setattr(xts_alias, "URL_TIMEOUT", per_url)
        started = time.monotonic()
        assert xts_alias.updates_needed(budget=budget) == []
        assert time.monotonic() - started < 2 * SLOWER
        assert received.is_set()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_adding_a_url_that_keeps_sending_fails_in_time(run, monkeypatch):
    asked = []
    monkeypatch.setattr(xts_alias.requests, "get", lambda *_a, **k: (asked.append(k), Trickle())[1])
    monkeypatch.setattr(xts_alias, "FETCH_BUDGET", 1, raising=False)
    started = time.monotonic()
    code, _, err = run("alias", "add", "http://host/web.xts")
    assert code == 2 and "Could not fetch http://host/web.xts" in err
    assert time.monotonic() - started < 3
    assert asked[0]["timeout"] == xts_alias.FETCH_TIMEOUT
    assert xts_alias.load_aliases() == {}
    assert not list(Path(xts_alias.CACHE_DIR).iterdir())


def test_removing_one_name_keeps_a_copy_another_names_by_another_path(run, sources):
    edited = xts_alias.load_aliases()["edited"]
    cached = Path(edited["cached_path"])
    other_spelling = str(cached.parent / ".." / cached.parent.name / cached.name)
    xts_alias.add_alias("twin", other_spelling, edited["source"])
    assert xts_alias.remove_alias("edited")
    assert cached.is_file()


@UNIX
def test_a_url_copy_gets_the_mode_the_umask_gives(run, monkeypatch):
    monkeypatch.setattr(xts_alias.requests, "get", lambda *_a, **_k: Reply(GOOD % "web"))
    old = os.umask(0o022)
    try:
        assert run("alias", "add", "http://host/web.xts")[0] == 0
    finally:
        os.umask(old)
    cached = Path(xts_alias.load_aliases()["web"]["cached_path"])
    assert cached.stat().st_mode & 0o777 == 0o644


def test_daily_url_check_does_not_follow_a_redirect(tmp_path, monkeypatch):
    """The daily check runs inside any xts command, so it never contacts a
    host the user didn't choose: a redirect counts as unreachable."""
    (cached := tmp_path / "web.xts").write_text(GOOD % "web", encoding="utf-8")
    info = {"source": "http://host/web.xts", "cached_path": str(cached)}
    asked = {}

    def get(url, **kwargs):
        asked.update(kwargs)
        reply = Reply("")
        reply.status_code, reply.is_redirect = 302, True
        return reply

    monkeypatch.setattr(xts_alias.requests, "get", get)
    monkeypatch.setattr(sys, "argv", ["xts", "--_xts-url-state", "1"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(info)))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    xts.main()
    assert asked.get("allow_redirects") is False
    assert out.getvalue() == "unreachable\n"


def test_list_check_still_follows_the_alias_url_redirect(tmp_path, monkeypatch):
    (cached := tmp_path / "web.xts").write_text(GOOD % "web", encoding="utf-8", newline="")
    asked = {}

    def get(url, **kwargs):
        asked.update(kwargs)
        return Reply(GOOD % "web")

    monkeypatch.setattr(xts_alias.requests, "get", get)
    info = {"source": "http://host/web.xts", "cached_path": str(cached)}
    assert xts_alias.alias_state(info, check_url=True) == "up to date"
    assert asked.get("allow_redirects", True) is True
