"""Connection settings for the loopback-only disposable test servers."""
import os


def database_test_port(variable: str) -> int:
    value = os.environ.get(variable, '')
    if not value.isascii() or not value.isdecimal() or len(value) > 5 or not 0 < int(value) <= 65535:
        raise RuntimeError(f'{variable} must be an isolated database port; run scripts/test_local.sh')
    return int(value)
