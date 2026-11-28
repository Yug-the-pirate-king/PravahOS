from functools import wraps
from collections import namedtuple
import threading
import logging

from django.utils import timezone


_logger = logging.getLogger(__name__)

ValueAndType = namedtuple("ValueAndType", ["value", "type"])

class ExpireLruCache:

    """ A simple cache decorator with expiration support, used for methods that frequently query the DB
    without requiring real-time freshness.
    Like functools.lru_cache, decorated functions cannot take unhashable arguments.
    :param expire_time: Expiration duration as datetime.timedelta (default: 3 minutes)
    :param enable_log: If True, log [function name, args, cache hit count] on each cache hit
    """

    def __init__(self, expire_time=timezone.timedelta(minutes=3), enable_log=False):
        assert isinstance(expire_time, timezone.timedelta), "expire_time must be a datetime.timedelta instance"
        self.expire_time = expire_time
        self.enable_log = enable_log
        self._dic = {}
        self._lock = threading.RLock()

    @staticmethod
    def _print_log(func, args, kwargs, count):
        _logger.info("%s: function name: %s, args: (%s), get cache count: %s" % (
            __name__,
            func.__name__,
            ", ".join([*[str(arg) for arg in args], *["%s=%s" % (k, v) for k, v in kwargs]]),
            count,
        ))

    def __call__(self, func):
        @wraps(func)
        def _func(*args, **kwargs):
            # Every argument passed to the decorated function must be hashable
            hashable_args = tuple((ValueAndType(value=arg, type=type(arg)) for arg in args))
            hashable_kwargs = frozenset((
                (k, ValueAndType(value=v, type=type(v))) for k, v in kwargs.items()
            ))
            key_ = hash((func, hashable_args, hashable_kwargs))
            with self._lock:
                if key_ in self._dic.keys():
                    if self._dic[key_]["latest_update_time"] + self.expire_time > timezone.now():
                        self._dic[key_]["count"] += 1
                        if self.enable_log:
                            self._print_log(func, args, kwargs, self._dic[key_]["count"])
                        return self._dic[key_]["result"]
            result = func(*args, **kwargs)
            with self._lock:
                self._dic[key_] = {
                    "result": result,
                    "latest_update_time": timezone.now(),
                    "count": 0,
                }
            return result
        return _func

'''
# Function-decorator version of ExpireLruCache, identical in behavior to the class-decorator version, for reference only

def ExpireLruCache(expire_time=timezone.timedelta(minutes=3), enable_log=False):

    _dic = {}
    _lock = threading.RLock()

    def _print_log(func, args, kwargs, count):
        _logger.info("%s: function name: %s, args: (%s), get cache count: %s" % (
            __name__,
            func.__name__,
            ", ".join([*[str(arg) for arg in args], *["%s=%s" % (k, v) for k, v in kwargs]]),
            count,
        ))

    def wrapper(func):
        @wraps(func)
        def _func(*args, **kwargs):
            nonlocal _dic
            hashable_args = tuple((ValueAndType(value=arg, type=type(arg)) for arg in args))
            hashable_kwargs = frozenset((
                (k, ValueAndType(value=v, type=type(v))) for k, v in kwargs.items()
            ))
            key_ = hash((func, hashable_args, hashable_kwargs))
            with _lock:
                if key_ in _dic.keys() and _dic[key_]["latest_update_time"] + expire_time > timezone.now():
                    _dic[key_]["count"] += 1
                    if enable_log:
                        _print_log(func, args, kwargs, _dic[key_]["count"])
                    return _dic[key_]["result"]
            result = func(*args, **kwargs)
            with _lock:
                _dic[key_] = {
                    "result": result,
                    "latest_update_time": timezone.now(),
                    "count": 0,
                }
            return result
        return _func

    return wrapper
'''
