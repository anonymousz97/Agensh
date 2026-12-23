"""Pure evidence rules shared by the task pack and the native run controller."""


def health_status(sha, state, expected):
    if not sha or sha != expected:
        return 'pending', 'waiting for a check on the current base'
    if state == 'success':
        return 'success', 'full suite passed on the current base'
    if state in ('failure', 'error'):
        return 'failure', 'full suite failed on the current base'
    return 'pending', 'full suite is missing or incomplete'


def check_result(commands, results, sha):
    """Every configured command needs exactly one matching exit code on this revision."""
    if not sha or not commands or not results or len(commands) != len(results):
        return 'pending'
    for command, item in zip(commands, results):
        if (not command or not isinstance(item, dict) or item.get('command') != command
                or item.get('head_sha') != sha or type(item.get('exit_code')) is not int):
            return 'pending'
    return 'failure' if any(item['exit_code'] for item in results) else 'success'


def approvals(reviews, author, head, reviewers):
    if not head or not reviewers:
        return {}
    latest = {}
    for review in sorted(reviews or [], key=lambda r: (r.get('submitted_at') or '', r.get('id', 0))):
        login = (review.get('user') or {}).get('login')
        if login and login != author and login in reviewers and review.get('state') in ('APPROVED', 'REQUEST_CHANGES'):
            latest[login] = review
    return {login: item for login, item in latest.items()
            if item['state'] == 'APPROVED' and item.get('commit_id') == head
            and not item.get('stale') and not item.get('dismissed')}
