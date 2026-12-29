"""Bounded HTTP retries before streaming, plus filtered work-tree progress checks."""
from email.utils import parsedate_to_datetime
import http.client
import math
import re
import time


def delay(value, attempt):
    if not value:
        return 2 ** (attempt + 1)
    try:
        if re.fullmatch('[0-9]{1,9}', value):
            seconds = int(value)
        else:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                return None
            seconds = math.ceil(date.timestamp() - time.time())
        return max(1, seconds) if seconds <= 60 else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def post(upstream, establish, path, body, headers, reserve=None):
    # Respect the selected route. Never replay an ambiguous send or a partial body.
    for attempt in range(3):
        try:
            upstream.sock = establish()
        except (OSError, http.client.HTTPException):
            if attempt == 2:
                raise
            time.sleep(2 ** (attempt + 1))
            continue
        upstream.sock.settimeout(600)
        if reserve: reserve()
        upstream.request('POST', path, body, headers)
        response = upstream.getresponse()
        if attempt == 2 or response.status not in (429, 502, 503):
            return response
        wait = delay(response.getheader('Retry-After'), attempt)
        if wait is None:
            return response
        response.close()
        upstream.close()
        time.sleep(wait)


def stalled(history, progress, prior):
    """Stop after three rounds with no new tree outside handoff records."""
    recent = progress.get('recent', [])
    if not isinstance(recent, list) or len(recent)>4 or not all(
            isinstance(item,str) and re.fullmatch('[0-9a-f]{40}',item) for item in recent):
        raise SystemExit('续跑进度记录异常')
    if not recent or recent[-1] != prior:
        recent = [prior]
    current = progress['head']
    progress['recent'] = (recent+[current])[-4:]
    paths = ('--','.',':(exclude)HANDOFF.md',':(exclude)docs/progress.md',
             ':(exclude)clashtui/docs/progress.md')
    repeated = any(not history.git('diff','--no-ext-diff','--shortstat',old,current,*paths)
                   for old in reversed(recent))
    n = progress.get('stale',0)
    if type(n) is not int or not 0<=n<=3:
        raise SystemExit('续跑计数异常')
    progress['stale'] = min(3,n+1) if repeated else 0
    return progress['stale']>=3
