"""Starting a task that has dormant subtasks, with a terminal and without one, under a real task in a throwaway dir."""
import json
import os
import pty
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(params=['~/.task', 'TW_TASK_DIR'])
def box(tmp_path, request):
    task_dir = tmp_path / ('.task' if request.param == '~/.task' else 'elsewhere')
    (task_dir / 'hooks').mkdir(parents=True)
    for f in ('on-modify_subtask.py', 'on-exit_subtask.py'):
        shutil.copy2(REPO / f, task_dir / 'hooks' / f)
        os.chmod(task_dir / 'hooks' / f, 0o755)
    rc = tmp_path / 'rc'
    rc.write_text(f'data.location={task_dir}\nconfirmation=off\ninclude {REPO}/subtask.rc\n')
    env = {k: v for k, v in os.environ.items() if not k.startswith('TW_')}
    env.update(HOME=str(tmp_path), TASKRC=str(rc))
    if request.param == 'TW_TASK_DIR':
        env['TW_TASK_DIR'] = str(task_dir)

    class Box:
        dir = task_dir

        def task(self, *args, **more):
            """No terminal: a session of its own."""
            return subprocess.run(['task', *args], env={**env, **more}, stdin=subprocess.DEVNULL, capture_output=True,
                                  text=True, start_new_session=True, timeout=30)

        def answer(self, keys, *args):
            """In a terminal, with keys typed."""
            pid, fd = pty.fork()
            if not pid:
                os.execvpe('task', ['task', *args], env)
            os.write(fd, keys.encode())
            out = b''
            try:
                while chunk := os.read(fd, 4096):
                    out += chunk
            except OSError:
                pass
            os.waitpid(pid, 0)
            return out.decode()

        def tasks(self):
            return {t['description']: t for t in json.loads(self.task('rc.hooks=off', 'export').stdout)}

    b = Box()
    b.task('add', 'Paint fence')
    b.task('1', 'annotate', '--', '- [ ] buy paint')
    return b


def test_without_a_terminal_the_start_goes_through(box):
    r = box.task('1', 'start')
    assert r.returncode == 0, r.stderr
    assert 'skipping subtask activation' in r.stderr and 'Hook Error' not in r.stderr
    tasks = box.tasks()
    assert 'start' in tasks['Paint fence'] and list(tasks) == ['Paint fence']
    assert tasks['Paint fence']['annotations'][0]['description'] == '- [ ] buy paint'


def test_a_client_is_told_it_needs_a_terminal(box):
    r = box.task('1', 'start', TW_NOINTERACT='1')
    assert r.returncode and 'tw_needs_pty' in r.stdout + r.stderr
    assert 'start' not in box.tasks()['Paint fence']


def test_in_a_terminal_yes_makes_the_task(box):
    box.answer('y\r', '1', 'start')
    tasks = box.tasks()
    child = tasks['buy paint']
    assert child['uuid'] in tasks['Paint fence']['depends']
    age = datetime.now(timezone.utc) - datetime.strptime(child['entry'], '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
    assert abs(age.total_seconds()) < 60, 'entry is in UTC'


def test_no_leaves_it_dormant(box):
    box.answer('n\r', '1', 'start')
    tasks = box.tasks()
    assert list(tasks) == ['Paint fence'] and 'start' in tasks['Paint fence']
