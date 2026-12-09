"""A10: a skill folder made elsewhere (a SKILL.md with the files beside it) imported onto an agent profile (agent_profiles) as outside text.

POST /api/workspace/profiles/skills {profile, version, zip_base64 | files: [{path, content_base64}], replace?} imports one; .../skills/delete {profile, version,
name} takes one off. Either is an edit of the profile: it is put forward again in the name of whoever did it, and waits for someone who did not change it to
read the text and confirm it (agent_profiles.confirm); until then the profile is used only in its own test chat. A token does neither (access.SIGNED_IN_POSTS).

What is imported is outside text, kept as it was sent and shown labelled as such (agent_profiles.imported_view). It goes to the model only inside a marked
block of its own, after the team's instructions (agent_profiles._skill_block), so each file, each path (the folder's own name in it), the skill's name and
its description are checked as a person's instructions are (agent_profiles._plain): no control character but a file's newlines and tabs, nothing like a
marker line (five or more dashes or equals signs in a row, lookalikes too) and none of the markers' words. The text decides nothing: what the profile may read is its scope, set by a person; every refusal is code that never reads it; it confirms nothing.

The folder: a zip, or the files of a folder as a browser sends them (each with its path inside the folder); one top folder is taken off. SKILL.md at its root,
named by its front matter (`name:`, lowercase letters, digits and '-') or else by the folder. Only .md and .txt files, UTF-8; at most MAX_FILES of them and
MAX_CHARS characters in all (all of it goes into the prompt); every path relative, with '/', and no '.' or '..' part; no symbolic link; sizes checked before
anything is unpacked, and again while it is. macOS's own __MACOSX/ and .DS_Store entries are passed over. Nothing is run: a script is refused, not imported."""
from __future__ import annotations

import base64
import binascii
import io
import re
import stat
import zipfile
import zlib

from ontology_poc_generator.agent_profiles import ProfileRefused, _builder, _content, _may_edit, _plain, _row, _version, _write, view
from ontology_poc_generator.lang import tr
from ontology_poc_generator.object_types import ENGLISH_NAME, element_row

MAX_SKILLS = 3                    # skills on one profile
MAX_FILES = 20                    # files in one skill folder
MAX_CHARS = 12000                 # characters of text in one skill, its files together: all of it goes into the prompt
MAX_FILE_BYTES = 64 * 1024        # one file, unpacked
MAX_ARCHIVE_BYTES = 512 * 1024    # the zip as sent, or the files of a folder together; and everything a zip unpacks to
MAX_ENTRIES = 64                  # entries of a zip or a folder, folders included
MAX_PATH = 300
MAX_DESCRIPTION = 1024
EXTENSIONS = ('.md', '.txt')
SKILL_FILE = 'SKILL.md'
NAME = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?')
SEGMENT = re.compile(r'[\w .-]{1,100}')   # letters (any script), digits, _, space, '.', '-'
BODY = MAX_ARCHIVE_BYTES * 4 // 3 + 64 * 1024   # the request: base64 grows the bytes by a third, plus the JSON around them


def _refuse(zh: str, en: str, status: int = 400):
    raise ProfileRefused(tr(zh, en), status)


def limits() -> dict:
    """The caps the page states beside the import."""
    return {'skills': MAX_SKILLS, 'files': MAX_FILES, 'chars': MAX_CHARS, 'file_bytes': MAX_FILE_BYTES, 'archive_bytes': MAX_ARCHIVE_BYTES, 'extensions': list(EXTENSIONS)}


def _shown(raw) -> str:
    return str(raw)[:120]


def _passed_over(path: str) -> bool:
    """The entries macOS adds to a zip it makes: not part of the folder."""
    return path.startswith('__MACOSX/') or path.rsplit('/', 1)[-1] == '.DS_Store'


def _path(raw) -> str:
    """A path inside the folder, checked: relative, with '/', no empty, '.' or '..' part, each part letters, digits, spaces, '.', '-' or '_'; and, since a
    file's path goes into the prompt (File: <path>) and the folder's name may name the skill, nothing in it like a marker line (_plain), as in a file's text."""
    parts = raw.split('/') if isinstance(raw, str) and 0 < len(raw) <= MAX_PATH else None
    if (parts is None or '\\' in raw or raw.startswith('/') or re.match(r'[A-Za-z]:', raw)
            or any(p in ('', '.', '..') or not SEGMENT.fullmatch(p) for p in parts)):
        _refuse(f'文件路径「{_shown(raw)}」不行：要写成文件夹里的相对路径，用 / 分隔，不能有 .. 或 .，每一段只用字母、数字、空格、.、- 和 _',
                f'The path "{_shown(raw)}" cannot be used: it must be relative to the folder, separated by /, with no .. or . part, each part letters, digits, spaces, ., - and _')
    return _plain(raw, f'文件路径「{_shown(raw)}」', f'The path "{_shown(raw)}"', newlines=False)


def _decoded(value, what: str) -> bytes:
    if not isinstance(value, str):
        _refuse(f'{what} 要写成 base64 文字', f'{what} must be base64 text')
    if len(value) > MAX_ARCHIVE_BYTES * 4 // 3 + 4:
        _refuse(f'技能文件夹最多 {MAX_ARCHIVE_BYTES // 1024} KB', f'A skill folder may be at most {MAX_ARCHIVE_BYTES // 1024} KB')
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        _refuse(f'{what} 不是有效的 base64', f'{what} is not valid base64')


def _too_big(path: str):
    _refuse(f'文件「{_shown(path)}」太大：一个文件解开后最多 {MAX_FILE_BYTES // 1024} KB', f'The file "{_shown(path)}" is too large: a file may be at most {MAX_FILE_BYTES // 1024} KB unpacked')


def _from_zip(value) -> list[tuple[str, bytes]]:
    """[(path, bytes)] of a zip's files: every entry's path checked, a symbolic link refused, each size checked from the header before it is read and again
    while it is read (a header may lie)."""
    data = _decoded(value, 'zip_base64')
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, OSError):
        _refuse('zip_base64 不是一个能读的 zip 文件', 'zip_base64 is not a zip file that can be read')
    out, total = [], 0
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ENTRIES:
            _refuse(f'一个技能文件夹最多 {MAX_ENTRIES} 项（文件夹也算），这个有 {len(infos)} 项', f'A skill folder holds at most {MAX_ENTRIES} entries (folders included); this one has {len(infos)}')
        for info in infos:
            name = info.filename
            if _passed_over(name):
                continue
            if stat.S_ISLNK(info.external_attr >> 16):
                _refuse(f'「{_shown(name)}」是符号链接：技能文件夹里不能有链接', f'"{_shown(name)}" is a symbolic link: a skill folder may hold no links')
            if info.is_dir():
                _path(name.rstrip('/'))
                continue
            _path(name)
            if info.file_size > MAX_FILE_BYTES:
                _too_big(name)
            total += info.file_size
            if total > MAX_ARCHIVE_BYTES:
                _refuse(f'技能文件夹解开后最多 {MAX_ARCHIVE_BYTES // 1024} KB', f'A skill folder may be at most {MAX_ARCHIVE_BYTES // 1024} KB unpacked')
            try:
                with archive.open(info) as f:
                    body = f.read(MAX_FILE_BYTES + 1)
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error, OSError, EOFError):
                _refuse(f'zip 里的「{_shown(name)}」读不出来（加密了，或者坏了）', f'"{_shown(name)}" in the zip cannot be read (encrypted, or damaged)')
            if len(body) > MAX_FILE_BYTES:
                _too_big(name)
            out.append((name, body))
    return out


def _from_files(value) -> list[tuple[str, bytes]]:
    """[(path, bytes)] of a folder's files as a browser sends them, each path checked."""
    if not isinstance(value, list) or not value or len(value) > MAX_ENTRIES or not all(isinstance(f, dict) for f in value):
        _refuse(f'files 写成 1 到 {MAX_ENTRIES} 个 {{path, content_base64}}', f'files is a list of 1 to {MAX_ENTRIES} {{path, content_base64}}')
    out, total = [], 0
    for f in value:
        path = f.get('path')
        if isinstance(path, str) and _passed_over(path):
            continue
        _path(path)
        body = _decoded(f.get('content_base64'), 'content_base64')
        if len(body) > MAX_FILE_BYTES:
            _too_big(path)
        total += len(body)
        if total > MAX_ARCHIVE_BYTES:
            _refuse(f'技能文件夹最多 {MAX_ARCHIVE_BYTES // 1024} KB', f'A skill folder may be at most {MAX_ARCHIVE_BYTES // 1024} KB')
        out.append((path, body))
    return out


def _front(text: str) -> dict:
    """The `name:` and `description:` lines of SKILL.md's front matter (between a first line '---' and the next '---'); nothing else of it is read."""
    found = {}
    if text.startswith('---\n'):
        end = text.find('\n---', 3)
        for line in text[4:end].split('\n') if end != -1 else []:
            key, sep, value = line.partition(':')
            if sep and key.strip() in ('name', 'description') and key.strip() not in found:
                found[key.strip()] = value.strip().strip('"\'').strip()
    return found


def read_folder(entries: list[tuple[str, bytes]]) -> dict:
    """{'name', 'description', 'files': [{'path', 'text'}]} (SKILL.md first, the rest by path) from a folder's files, every rule of the module's docstring checked."""
    if not entries:
        _refuse('技能文件夹是空的', 'The skill folder is empty')
    paths = [p for p, _ in entries]
    top = None
    if SKILL_FILE not in paths and all('/' in p for p in paths) and len({p.split('/', 1)[0] for p in paths}) == 1:
        top = paths[0].split('/', 1)[0]
        entries = [(p.split('/', 1)[1], b) for p, b in entries]
    for path, _ in entries:
        if not path.lower().endswith(EXTENSIONS):
            _refuse(f'「{_shown(path)}」不能导入：技能只导入 .md 和 .txt 文字文件（脚本、图片等不导入，也不运行），先把它拿掉',
                    f'"{_shown(path)}" cannot be imported: a skill imports .md and .txt text files only (no script, picture or the like is imported or run); take it out first')
    if len(entries) > MAX_FILES:
        _refuse(f'一个技能最多 {MAX_FILES} 个文件，这个有 {len(entries)} 个', f'A skill holds at most {MAX_FILES} files; this one has {len(entries)}')
    folded = [p.casefold() for p, _ in entries]
    if len(set(folded)) != len(folded):
        _refuse('技能文件夹里有两个同名的文件', 'The skill folder holds two files of the same name')
    if SKILL_FILE not in [p for p, _ in entries]:
        _refuse(f'技能文件夹的最上层要有 {SKILL_FILE}', f'A skill folder needs a {SKILL_FILE} at its top')
    files = []
    for path, body in sorted(entries, key=lambda e: (e[0] != SKILL_FILE, e[0])):
        try:
            text = body.decode('utf-8-sig')
        except UnicodeDecodeError:
            _refuse(f'「{_shown(path)}」不是 UTF-8 文字', f'"{_shown(path)}" is not UTF-8 text')
        text = text.replace('\r\n', '\n')
        _plain(text, f'导入的文件「{path}」', f'The imported file "{path}"', newlines=True)
        files.append({'path': path, 'text': text})
    chars = sum(len(f['text']) for f in files)
    if chars > MAX_CHARS:
        _refuse(f'一个技能的文字最多 {MAX_CHARS} 个字（都会进提示词），这个有 {chars} 个', f'A skill may hold at most {MAX_CHARS} characters of text (all of it goes into the prompt); this one has {chars}')
    front = _front(files[0]['text'])
    name = front.get('name') or top
    if not isinstance(name, str) or not NAME.fullmatch(name):
        _refuse(f'技能要有名字：{SKILL_FILE} 开头写 name:（小写字母、数字和 -，最多 64 个），或者把它放在这样命名的文件夹里',
                f'A skill needs a name: name: at the top of {SKILL_FILE} (lowercase letters, digits and -, at most 64), or a folder named so')
    _plain(name, '技能的名字', "The skill's name", newlines=False)   # Skill: <name> in the prompt; the pattern alone lets a run of dashes through
    description = front.get('description') or ''
    _plain(description, '技能的 description', "The skill's description", newlines=False)   # shown on the page beside the name
    if len(description) > MAX_DESCRIPTION:
        _refuse(f'description 最多 {MAX_DESCRIPTION} 个字', f'description may be at most {MAX_DESCRIPTION} characters')
    return {'name': name, 'description': description, 'files': files}


def _target(conn, user: dict | None, payload, keys: set[str], what_zh: str, what_en: str) -> dict:
    """The profile a request names, read at the version the person read: a builder's; the fields checked first, so a wrong request is 400 before anything is read."""
    if not _builder(user):
        _refuse(f'{what_zh}要搭建者', f'{what_en} needs a builder', 403)
    if not isinstance(payload, dict):
        _refuse('要写成一个对象', 'Send an object')
    extra = sorted(set(payload) - keys - {'profile', 'version', 'who'})   # who: the name typed under --no-auth (the server's signer)
    if extra:
        _refuse(f'没有这些字段：{"、".join(extra)}', f'No such field: {", ".join(extra)}')
    if not isinstance(payload.get('profile'), str) or not ENGLISH_NAME.fullmatch(payload['profile']):
        _refuse('profile 写智能体配置的英文名', 'profile is the English name of an agent profile')
    row = _row(conn, user, payload['profile'])
    _may_edit(conn, user, row)   # its edit list and the person's custom role (rights)
    _version(row, payload)
    return row


def import_skill(conn, user: dict | None, payload, who: str | None) -> dict:
    """POST /api/workspace/profiles/skills: the folder read and checked (read_folder), then the profile put forward again with it (a name it already holds only
    with replace: true, 409 otherwise; at most MAX_SKILLS). Returns the profile as `who` reads it."""
    if not _builder(user):
        _refuse('导入技能要搭建者', 'Importing a skill needs a builder', 403)
    if isinstance(payload, dict) and ('zip_base64' in payload) == ('files' in payload):
        _refuse('写 zip_base64（一个 zip）或 files（文件夹里的文件），只写一个', 'Send zip_base64 (a zip) or files (the files of a folder), one of them')
    row = _target(conn, user, payload, {'zip_base64', 'files', 'replace'}, '导入技能', 'Importing a skill')
    replace = payload.get('replace', False)
    if not isinstance(replace, bool):
        _refuse('replace 写 true 或 false', 'replace is true or false')
    skill = read_folder(_from_zip(payload['zip_base64']) if 'zip_base64' in payload else _from_files(payload['files']))
    content = _content(row)
    held = list(content.get('imported') or [])
    names = [s['name'] for s in held]
    if skill['name'] in names:
        if not replace:
            _refuse(f'这个智能体已经有叫 {skill["name"]} 的技能：要替换它就加 replace: true', f'This agent already has a skill named {skill["name"]}: to replace it, add replace: true', 409)
        held[names.index(skill['name'])] = skill
    elif len(held) >= MAX_SKILLS:
        _refuse(f'一个智能体最多导入 {MAX_SKILLS} 个技能：先删掉一个', f'An agent holds at most {MAX_SKILLS} imported skills: delete one first')
    else:
        held.append(skill)
    _write(conn, row, {**content, 'imported': held}, who)
    return view(conn, user, element_row(conn, row['element_id']))


def delete_skill(conn, user: dict | None, payload, who: str | None) -> dict:
    """POST /api/workspace/profiles/skills/delete {profile, version, name}: the profile put forward again without it."""
    row = _target(conn, user, payload, {'name'}, '删除导入的技能', 'Deleting an imported skill')
    name = payload.get('name')
    if not isinstance(name, str):
        _refuse('name 写导入的技能的名字', 'name is the name of an imported skill')
    content = _content(row)
    held = content.get('imported') or []
    if name not in [s['name'] for s in held]:
        _refuse('这个智能体没有叫这个名字的导入技能', 'This agent has no imported skill of that name', 404)
    rest = [s for s in held if s['name'] != name]
    _write(conn, row, {**{k: v for k, v in content.items() if k != 'imported'}, **({'imported': rest} if rest else {})}, who)
    return view(conn, user, element_row(conn, row['element_id']))
