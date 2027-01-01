"""A process-scoped macOS idle-sleep assertion; never change system settings."""
from contextlib import contextmanager
import os
import shutil
import subprocess
import sys
import time

from ..core.contracts import write_json


@contextmanager
def keep_awake(run, enabled, emit):
    executable = shutil.which('caffeinate') if enabled and sys.platform == 'darwin' else None
    if not executable:
        yield
        return
    record = {'owner_pid':os.getpid(), 'started':time.time(), 'ended':None,
              'purpose':'Prevent idle system sleep only; lid closure can still suspend the machine.',
              'pid':None, 'active':False}
    process = None
    try:
        try:
            process = subprocess.Popen([executable, '-i', '-w', str(os.getpid())],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            record.update(pid=process.pid, active=process.poll() is None)
        except OSError as error:
            record['error'] = str(error)
        write_json(run / 'power-assertion.json',record)
        emit('power_assertion',record)
        yield
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        record.update(ended=time.time(),active=False)
        write_json(run / 'power-assertion.json',record)
        emit('power_assertion_released',record)
