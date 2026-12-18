"""Schema version of the workspace file (stub: the tests come first; the behaviour follows in the next commit)."""


class SchemaError(RuntimeError):
    pass


class SchemaTooNew(SchemaError):
    pass


class SchemaUpgradeError(SchemaError):
    pass


def _legacy(conn):
    raise NotImplementedError


STEPS = [(1, 'legacy_open', _legacy)]


def current() -> int:
    return STEPS[-1][0]


def _hook(name: str) -> None:
    pass
