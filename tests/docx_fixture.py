"""An invented Word (.docx) file built in code, for the W4 tests: Word auto-numbering (numbering.xml, two levels, a restart), a table and embedded
figures (a PNG, and an EMF that is not read). No customer material: the clauses are the invented dosing-pump wording of tests/fixtures/dosing."""
from __future__ import annotations

import io
import struct
import zipfile
import zlib

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
NS = (f'xmlns:w="{W}" xmlns:r="{R}" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
      'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
      'xmlns:v="urn:schemas-microsoft-com:vml"')


def png(width: int = 2, height: int = 2, rgb: tuple = (200, 30, 30)) -> bytes:
    """A small valid PNG of one colour."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    raw = b''.join(b'\x00' + bytes(rgb) * width for _ in range(height))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw))
            + chunk(b'IEND', b''))


EMF = b'\x01\x00\x00\x00' + b'\x00' * 36 + b' EMF' + b'\x00' * 40   # an EMF header: Word's vector pictures, not read


def text_run(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'


def picture(rel: str) -> str:
    return (f'<w:r><w:drawing><wp:inline><a:graphic><a:graphicData><pic:pic><pic:blipFill><a:blip r:embed="{rel}"/></pic:blipFill></pic:pic>'
            '</a:graphicData></a:graphic></wp:inline></w:drawing></w:r>')


def para(*runs: str, num: tuple[int, int] | None = None, style: str | None = None) -> str:
    props = ''
    if style or num:
        props = '<w:pPr>' + (f'<w:pStyle w:val="{style}"/>' if style else '') + (
            f'<w:numPr><w:ilvl w:val="{num[1]}"/><w:numId w:val="{num[0]}"/></w:numPr>' if num else '') + '</w:pPr>'
    return f'<w:p>{props}{"".join(runs)}</w:p>'


def table(rows: list[list[str]]) -> str:
    return '<w:tbl>' + ''.join('<w:tr>' + ''.join(f'<w:tc>{para(text_run(c))}</w:tc>' for c in row) + '</w:tr>' for row in rows) + '</w:tbl>'


# Two levels: "4." then "4.1"; the first level starts at 4. numId 1 uses it as it is; the bullet list (numId 2) gives no number.
NUMBERING = f'''<w:numbering {NS}>
<w:abstractNum w:abstractNumId="0">
 <w:lvl w:ilvl="0"><w:start w:val="4"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl>
 <w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1.%2"/></w:lvl>
</w:abstractNum>
<w:abstractNum w:abstractNumId="1">
 <w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="•"/></w:lvl>
</w:abstractNum>
<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>
<w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>
</w:numbering>'''

TITLE = 'Dosing pump controller, Word edition (invented for tests)'
CLAUSE_41 = 'When start_cmd changes from 0 to 1 while the pump is in Standby, the controller shall enter Priming.'
CLAUSE_42 = 'When the flow rate has stayed above 5 L/h for at least 3 s during Priming, the controller shall enter Dosing.'
CLAUSE_51 = 'In dose modes 1, 5 and 6 the pump run command shall be 0.'
TABLE = [['dose_mode', 'pump_run_cmd'], ['2', '1'], ['5', '0']]


def spec_docx(figures: bool = True, figure_words: str = '') -> bytes:
    """4. Start-up / 4.1 / 4.2 / 4.3 (a figure and nothing else, or `figure_words` before it) / 5. Dose modes / 5.1 (the second level restarts) / a table /
    a bullet / an EMF figure."""
    body = [para(text_run(TITLE)),
            para(text_run('Start-up'), num=(1, 0)),
            para(text_run(CLAUSE_41), num=(1, 1)),
            para(text_run(CLAUSE_42), num=(1, 1)),
            para((text_run(figure_words) if figure_words else '') + (picture('rId10') if figures else ''), num=(1, 1)),
            para(text_run('Dose modes'), num=(1, 0)),
            para(text_run(CLAUSE_51), num=(1, 1)),
            table(TABLE),
            para(text_run('Modes 1, 5 and 6 are the stopped modes.'), num=(2, 0)),
            para(text_run('Wiring sketch: '), picture('rId11') if figures else '')]
    document = f'<w:document {NS}><w:body>{"".join(body)}</w:body></w:document>'
    rels = (f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId10" Type="{R}/image" Target="media/image1.png"/>'
            f'<Relationship Id="rId11" Type="{R}/image" Target="media/image2.emf"/>'
            f'<Relationship Id="rId12" Type="{R}/numbering" Target="numbering.xml"/></Relationships>')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr('word/document.xml', document)
        z.writestr('word/numbering.xml', NUMBERING)
        z.writestr('word/_rels/document.xml.rels', rels)
        if figures:
            z.writestr('word/media/image1.png', png())
            z.writestr('word/media/image2.emf', EMF)
    return buffer.getvalue()


def numbered_docx(levels: str, body: str) -> bytes:
    """A Word file whose list 1 has the given w:lvl elements (abstract list 0) and the given body: for numbering a hostile file may carry."""
    numbering = (f'<w:numbering {NS}><w:abstractNum w:abstractNumId="0">{levels}</w:abstractNum>'
                 f'<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('word/document.xml', f'<w:document {NS}><w:body>{body}</w:body></w:document>')
        z.writestr('word/numbering.xml', numbering)
    return buffer.getvalue()


def level(ilvl: str, start: str, fmt: str, text: str = '%1.') -> str:
    return f'<w:lvl w:ilvl="{ilvl}"><w:start w:val="{start}"/><w:numFmt w:val="{fmt}"/><w:lvlText w:val="{text}"/></w:lvl>'


def numbered(text: str, ilvl: str = '0') -> str:
    return f'<w:p><w:pPr><w:numPr><w:ilvl w:val="{ilvl}"/><w:numId w:val="1"/></w:numPr></w:pPr>{text_run(text)}</w:p>'
