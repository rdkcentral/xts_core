import os
import subprocess
import sys
from unittest.mock import patch

import pytest

sys.path.append(os.path.join(os.path.dirname(__file__), '../src'))

from xts_core import xts_skills
from xts_core.xts import XTS


def git(*args, cwd):
    subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t',
                        'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'})


def commit_skill(repo, text):
    (repo / 'skills' / 'demo').mkdir(parents=True, exist_ok=True)
    (repo / 'skills' / 'demo' / 'SKILL.md').write_text(text)
    git('add', '.', cwd=repo)
    git('commit', '-q', '-m', text, cwd=repo)


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / 'home'
    (home / '.claude').mkdir(parents=True)
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.delenv('XTS_NO_SKILL_CHECK', raising=False)
    return home


@pytest.fixture
def upstream(tmp_path):
    repo = tmp_path / 'upstream'
    repo.mkdir()
    git('init', '-q', '-b', 'develop', cwd=repo)
    commit_skill(repo, 'v1')
    return repo


@pytest.fixture
def skills_list(tmp_path, upstream):
    path = tmp_path / 'skills.list'
    path.write_text(f'# name repo ref folder\ndemo {upstream} develop skills/demo\n')
    return path


def installed_copies(home):
    return [home / '.agents' / 'skills' / 'demo', home / '.claude' / 'skills' / 'demo']


def test_install_copies_skill_to_each_agent_with_its_commit(home, upstream, skills_list):
    assert xts_skills.cmd_install(str(skills_list), []) == 0
    head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=upstream,
                          capture_output=True, text=True).stdout.strip()
    for copy in installed_copies(home):
        assert (copy / 'SKILL.md').read_text() == 'v1'
        assert (copy / '.source').read_text().split() == [str(upstream), 'develop', 'skills/demo', head]


def test_claude_folder_only_used_where_claude_is_set_up(home, skills_list):
    (home / '.claude').rmdir()
    xts_skills.cmd_install(str(skills_list), [])
    assert (home / '.agents' / 'skills' / 'demo').is_dir()
    assert not (home / '.claude').exists()


def test_status_ok_then_moved_when_upstream_commits(home, upstream, skills_list):
    xts_skills.cmd_install(str(skills_list), [])
    copies = xts_skills.installed()['demo']
    assert xts_skills.status('demo', copies, None) == 'ok'
    commit_skill(upstream, 'v2')
    assert xts_skills.status('demo', copies, None).startswith('moved ')


def test_update_installs_only_what_moved(home, upstream, skills_list, capsys):
    xts_skills.cmd_install(str(skills_list), [])
    assert xts_skills.cmd_update([]) == 0
    assert 'All skills are up to date.' in capsys.readouterr().out
    commit_skill(upstream, 'v2')
    assert xts_skills.cmd_update([]) == 0
    assert 'updated demo' in capsys.readouterr().out
    for copy in installed_copies(home):
        assert (copy / 'SKILL.md').read_text() == 'v2'


def test_missing_copy_is_reported_without_network(home, skills_list):
    xts_skills.cmd_install(str(skills_list), [])
    import shutil
    shutil.rmtree(home / '.claude' / 'skills' / 'demo')
    with patch.object(xts_skills, 'remote_commit', side_effect=AssertionError('network')):
        state = xts_skills.status('demo', xts_skills.installed()['demo'], None, remote=False)
    assert state == 'missing from ~/.claude/skills'


def test_unreachable_repo_is_never_reported_as_up_to_date(home, upstream, skills_list):
    xts_skills.cmd_install(str(skills_list), [])
    import shutil
    shutil.rmtree(upstream)
    state = xts_skills.status('demo', xts_skills.installed()['demo'], None)
    assert state.startswith('unreachable')
    assert state != 'ok'


def test_old_copilot_copy_is_a_duplicate_and_install_removes_it(home, skills_list):
    old = home / '.copilot' / 'skills' / 'demo'
    old.mkdir(parents=True)
    (old / '.source').write_text('x/y develop skills/demo\n')
    xts_skills.cmd_install(str(skills_list), [])
    assert not old.exists()


def test_remote_checked_at_most_once_a_day(home, upstream, skills_list):
    xts_skills.cmd_install(str(skills_list), [])
    assert xts_skills.stale_skills(now=1000.0) == []
    commit_skill(upstream, 'v2')
    with patch.object(xts_skills.time, 'time', return_value=1000.0):
        xts_skills._save_check([])
    assert xts_skills.stale_skills(now=1000.0 + 60) == []
    assert xts_skills.stale_skills(now=1000.0 + xts_skills.CHECK_INTERVAL) == ['demo']


def test_notice_goes_to_stderr_only(home, upstream, skills_list, capsys):
    xts_skills.cmd_install(str(skills_list), [])
    capsys.readouterr()
    commit_skill(upstream, 'v2')
    xts_skills.notice()
    out = capsys.readouterr()
    assert out.out == ''
    assert 'skills need updating: demo' in out.err
    assert 'xts skills update' in out.err


def test_notice_silent_when_nothing_installed(home, capsys):
    xts_skills.notice()
    assert capsys.readouterr().err == ''


def test_notice_can_be_turned_off(home, upstream, skills_list, capsys, monkeypatch):
    xts_skills.cmd_install(str(skills_list), [])
    commit_skill(upstream, 'v2')
    capsys.readouterr()
    monkeypatch.setenv('XTS_NO_SKILL_CHECK', '1')
    xts_skills.notice()
    assert capsys.readouterr().err == ''


def test_notice_never_breaks_the_command(home, capsys):
    with patch.object(xts_skills, 'stale_skills', side_effect=RuntimeError('boom')):
        xts_skills.notice()
    assert capsys.readouterr().err == ''


def test_install_named_skill_at_another_ref(home, upstream, skills_list):
    git('tag', 'v1.0', cwd=upstream)
    commit_skill(upstream, 'v2')
    assert xts_skills.cmd_install(str(skills_list), ['demo@v1.0']) == 0
    copy = home / '.agents' / 'skills' / 'demo'
    assert (copy / 'SKILL.md').read_text() == 'v1'
    assert (copy / '.source').read_text().split()[1] == 'v1.0'


def test_list_ref_change_needs_update(home, upstream, skills_list):
    git('tag', 'v1.0', cwd=upstream)
    xts_skills.cmd_install(str(skills_list), [])
    skills_list.write_text(f'demo {upstream} v1.0 skills/demo\n')
    catalogue = {s['name']: s for s in xts_skills.read_list(str(skills_list))}
    assert xts_skills.status('demo', xts_skills.installed()['demo'], catalogue['demo']) == \
        'ref changed develop → v1.0'


def test_bad_list_line_is_rejected(tmp_path):
    bad = tmp_path / 'bad.list'
    bad.write_text('demo only-two\n')
    with pytest.raises(ValueError):
        xts_skills.read_list(str(bad))


def test_remove_takes_every_copy(home, skills_list):
    xts_skills.cmd_install(str(skills_list), [])
    xts_skills.cmd_remove(['demo'])
    assert not any(copy.exists() for copy in installed_copies(home))


def test_cli_skills_list_shows_status(home, upstream, skills_list, capsys):
    with patch.object(sys, 'argv', ['xts', 'skills', 'install', str(skills_list)]):
        with pytest.raises(SystemExit) as e:
            XTS().run()
    assert e.value.code == 0
    commit_skill(upstream, 'v2')
    with patch.object(sys, 'argv', ['xts', 'skills', 'list']):
        with pytest.raises(SystemExit) as e:
            XTS().run()
    out = capsys.readouterr().out
    assert e.value.code == 0
    assert 'demo' in out and 'moved' in out
    assert 'Run: xts skills update' in out


def test_cli_notice_does_not_change_exit_code(home, upstream, skills_list, capsys):
    xts_skills.cmd_install(str(skills_list), [])
    commit_skill(upstream, 'v2')
    capsys.readouterr()
    with patch.object(sys, 'argv', ['xts', 'alias', 'list']):
        with pytest.raises(SystemExit) as e:
            XTS().run()
    assert e.value.code == 0
    assert 'skills need updating: demo' in capsys.readouterr().err
