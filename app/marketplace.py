"""Provider-independent retry policy; demo transport never contacts real marketplaces."""
from dataclasses import dataclass
from typing import Callable
import time

@dataclass(frozen=True)
class Response:
    status: int
    data: dict
    retry_after: float | None = None

class UpstreamError(Exception):
    pass

def fetch_with_retry(send: Callable[[], Response], *, sleep=time.sleep, max_attempts=3):
    if max_attempts < 1:
        raise ValueError('max_attempts must be positive')
    for attempt in range(max_attempts):
        response = send()
        if 200 <= response.status < 300:
            return response.data
        if response.status not in (429,500,502,503,504) or attempt == max_attempts-1:
            raise UpstreamError(f'upstream returned {response.status}')
        delay = min(30, max(0, response.retry_after)) if response.retry_after is not None else min(30, 0.25 * 2**attempt)
        sleep(delay)
    raise AssertionError('unreachable')
