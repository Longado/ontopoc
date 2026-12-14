"""How much one upload or one pull may bring in, and how long a source's statement may run: settings a self-hosted install raises, read once from the environment
at first use (as heavy_work reads its own). Unset, each is today's constant in the module that owns it, read when it is asked for, so a test that patches the constant
still moves it:

    ONTOPOC_UPLOAD_MAX_BYTES    one table file staged for a workspace upload, in bytes (company_sources.MAX_BYTES, 10 MiB)
    ONTOPOC_UPLOAD_MAX_CELLS    cells below the header of one CSV file for a workspace upload (company_sources.MAX_CELLS, 1,000,000); a file read whole is
                                also held, as always, to MAX_CELLS cells on every line, its header included; an Excel file stays at
                                company_sources.MAX_CELLS whatever this says, because openpyxl holds what it reads
    ONTOPOC_PULL_MAX_ROWS       rows one pull from a database may bring (source_connect.MAX_PULL_ROWS, 500,000)
    ONTOPOC_PULL_MAX_BYTES      the payload one pull may bring, in bytes (source_connect.MAX_PULL_BYTES, 200 MiB)
    ONTOPOC_STATEMENT_SECONDS   how long a database source's statement may run (source_connect.STATEMENT_SECONDS, 60)
    ONTOPOC_IMPORT_COPY_ROWS    rows a staged import copies into the workspace per write transaction (COPY_ROWS here, 100,000; 0: the whole table in one); a
                                smaller number lets other writes in between a large copy's pieces
    ONTOPOC_STAGED_FILES        table files one person may have staged and not yet uploaded, and so the files one upload may carry (STAGED_FILES here,
                                100); past it a new one is refused in words until some are used, discarded or an hour old
    ONTOPOC_STAGED_BYTES        the bytes of those files together (unset: ONTOPOC_STAGED_FILES files at ONTOPOC_UPLOAD_MAX_BYTES each, so an upload the
                                other two allow always fits); the same
    ONTOPOC_DISK_RESERVE_BYTES  free disk no import above the old caps may write into, whoever imports (DISK_RESERVE_BYTES here, 1 GiB): such staging and
                                pulls are refused in words when what they may write would leave less; at or below the old caps an import needs what it did

A value that is not a whole number between the least and the most the setting takes is not used: the default is, and the service's log says so. The public demo
sets none.
An admin reads the values in force, with the name of each setting, on the readiness answer (said)."""
from __future__ import annotations

from importlib import import_module   # bound here: a test that patches importlib.import_module for a driver leaves the defaults alone
import logging
import os
import threading

LOG = logging.getLogger(__name__)
COPY_ROWS = 100_000   # ONTOPOC_IMPORT_COPY_ROWS unset: measured, a concurrent write's worst wait behind a 2,000,000-row copy 3.98 s in pieces, 6.07 s whole
STAGED_FILES = 100   # ONTOPOC_STAGED_FILES unset
STAGED_BYTES = 0   # ONTOPOC_STAGED_BYTES unset: worked out from the other two (staged_bytes)
DISK_RESERVE_BYTES = 1024 ** 3   # ONTOPOC_DISK_RESERVE_BYTES unset

GIB = 1024 ** 3
SETTINGS = {   # name -> (the module that owns the default, its constant, the least value taken, the most)
    'ONTOPOC_UPLOAD_MAX_BYTES': ('company_sources', 'MAX_BYTES', 1, 64 * GIB),
    'ONTOPOC_UPLOAD_MAX_CELLS': ('company_sources', 'MAX_CELLS', 1, 10 ** 10),
    'ONTOPOC_PULL_MAX_ROWS': ('source_connect', 'MAX_PULL_ROWS', 1, 10 ** 10),
    'ONTOPOC_PULL_MAX_BYTES': ('source_connect', 'MAX_PULL_BYTES', 1, 1024 * GIB),
    'ONTOPOC_STATEMENT_SECONDS': ('source_connect', 'STATEMENT_SECONDS', 1, 7 * 24 * 3600),   # a socket timeout past this overflows on some platforms
    'ONTOPOC_IMPORT_COPY_ROWS': ('import_limits', 'COPY_ROWS', 0, 10 ** 10),
    'ONTOPOC_STAGED_FILES': ('import_limits', 'STAGED_FILES', 1, 10 ** 4),
    'ONTOPOC_STAGED_BYTES': ('import_limits', 'STAGED_BYTES', 1, 1024 * GIB),
    'ONTOPOC_DISK_RESERVE_BYTES': ('import_limits', 'DISK_RESERVE_BYTES', 0, 64 * 1024 * GIB),
}

_SET: dict[str, int] | None = None   # the settings the environment gives, read at first use (tests call reset)
_MADE = threading.Lock()


def from_environment(env) -> dict[str, int]:
    """{name: value} for each setting the environment gives a usable value; the rest are left to their defaults."""
    out = {}
    for name, (_, _, least, most) in SETTINGS.items():
        raw = env.get(name)
        if raw in (None, ''):
            continue
        try:
            value = int(str(raw).strip().replace('_', ''))
        except ValueError:
            value = None
        if value is None or not least <= value <= most:
            LOG.warning('%s=%r cannot be used: the default is used', name, raw)
            continue
        out[name] = value
    return out


def _given() -> dict[str, int]:
    global _SET
    with _MADE:
        if _SET is None:
            _SET = from_environment(os.environ)
        return _SET


def reset() -> None:
    """Read the environment again at the next use (tests)."""
    global _SET
    with _MADE:
        _SET = None


def default(name: str) -> int:
    module, constant, _, _ = SETTINGS[name]
    return getattr(import_module(f'ontology_poc_generator.{module}'), constant)


def value(name: str) -> int:
    """The value in force: the environment's, else the owning module's constant as it is now."""
    given = _given()
    return given[name] if name in given else default(name)


def upload_max_bytes() -> int:
    return value('ONTOPOC_UPLOAD_MAX_BYTES')


def upload_max_cells() -> int:
    return value('ONTOPOC_UPLOAD_MAX_CELLS')


def pull_max_rows() -> int:
    return value('ONTOPOC_PULL_MAX_ROWS')


def pull_max_bytes() -> int:
    return value('ONTOPOC_PULL_MAX_BYTES')


def statement_seconds() -> int:
    return value('ONTOPOC_STATEMENT_SECONDS')


def copy_rows() -> int:
    return value('ONTOPOC_IMPORT_COPY_ROWS')


def staged_files() -> int:
    return value('ONTOPOC_STAGED_FILES')


def staged_bytes() -> int:
    return value('ONTOPOC_STAGED_BYTES') or staged_files() * upload_max_bytes()


def disk_reserve_bytes() -> int:
    return value('ONTOPOC_DISK_RESERVE_BYTES')


def said(admin: bool) -> dict:
    """The limits in force, for the readiness answer: {key: value} for anyone signed in (the page says the upload limit before a file is sent); an admin also reads
    {key: {'value', 'default', 'setting'}}."""
    keys = {'upload_max_bytes': 'ONTOPOC_UPLOAD_MAX_BYTES', 'upload_max_cells': 'ONTOPOC_UPLOAD_MAX_CELLS', 'pull_max_rows': 'ONTOPOC_PULL_MAX_ROWS',
            'pull_max_bytes': 'ONTOPOC_PULL_MAX_BYTES', 'statement_seconds': 'ONTOPOC_STATEMENT_SECONDS', 'copy_rows': 'ONTOPOC_IMPORT_COPY_ROWS',
            'staged_files': 'ONTOPOC_STAGED_FILES', 'staged_bytes': 'ONTOPOC_STAGED_BYTES'}
    worked = {'staged_bytes': staged_bytes}   # a default worked out from other settings
    if admin:
        return {key: {'value': worked[key]() if key in worked else value(name), 'default': default(name), 'setting': name} for key, name in keys.items()}
    return {key: worked[key]() if key in worked else value(name) for key, name in keys.items()}
