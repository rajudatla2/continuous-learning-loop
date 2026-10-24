"""Advisory inter-process locking for trusted local store writers (POSIX)."""
from contextlib import contextmanager
import fcntl
from pathlib import Path
import time


@contextmanager
def store_lock(data_root: str, timeout: float = 10):
    root = Path(data_root)
    root.mkdir(parents=True, exist_ok=True)
    with (root / '.writer.lock').open('a') as handle:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError('store writer lock timed out')
                time.sleep(0.05)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def locked_store(method):
    from functools import wraps
    @wraps(method)
    def wrapped(config, *args, **kwargs):
        with store_lock(config.data_root):
            return method(config, *args, **kwargs)
    return wrapped
