"""Bounded, isolated embedded-text parsing. No OCR or external actions."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import threading

MAX_PDF_PAGES = 300
PARSER_WALL_SECONDS = 8
MAX_DOCX_EXPANDED_BYTES = 20 * 1024 * 1024
_PARSER_SLOTS = threading.BoundedSemaphore(2)


def extract_binary(raw: bytes, extension: str) -> dict:
    from app.agents.document_extraction import ExtractionFailure
    if not _PARSER_SLOTS.acquire(blocking=False):
        raise ExtractionFailure("extraction_capacity", "Document parser is busy; try again shortly")
    try:
        result = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).resolve()), extension],
            input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=PARSER_WALL_SECONDS, check=False,
            # Parser children never inherit API credentials or provider configuration.
            env={},
        )
    except subprocess.TimeoutExpired:
        raise ExtractionFailure("extraction_timeout", "Document parsing exceeded the 8-second resource limit") from None
    finally:
        _PARSER_SLOTS.release()
    if result.returncode != 0:
        raise ExtractionFailure("extraction_resource_limit", "Document parsing failed within the resource limits")
    try: parsed = json.loads(result.stdout)
    except (ValueError, UnicodeError):
        raise ExtractionFailure("malformed_document", "Document parser could not return a valid result") from None
    if "error" in parsed:
        details = {
            key: parsed[key]
            for key in ("page_count", "page_limit")
            if isinstance(parsed.get(key), int)
        }
        raise ExtractionFailure(parsed["error"], parsed["message"], details)
    return parsed


CHUNK_CHARACTERS = 2400
MAX_CHUNKS = 1024
MAX_INDEXED_CHARACTERS = 2_000_000

class Sections:
    def __init__(self):
        self.chunks=[];self.characters=0;self.truncated=False
    def add(self,text,location,section='',page=None):
        for offset in range(0,len(text),CHUNK_CHARACTERS):
            part=text[offset:offset+CHUNK_CHARACTERS]
            if len(self.chunks)>=MAX_CHUNKS or self.characters+len(part)>MAX_INDEXED_CHARACTERS:
                self.truncated=True;return
            self.chunks.append(dict(id=f's{len(self.chunks)+1:04}',section=section,location=location,page=page,text=part))
            self.characters+=len(part)
    def result(self,warnings,**coverage):
        if self.truncated:warnings.append('Extraction stopped at a bounded section/resource limit; later content is unavailable.')
        return dict(text='\n'.join('['+c['location']+'] '+c['text'] for c in self.chunks),chunks=self.chunks,truncated=self.truncated,warnings=warnings,coverage=dict(indexed_characters=self.characters,total_chunks=len(self.chunks),extraction_complete=not self.truncated,**coverage))

def _pdf(raw):
    from io import BytesIO
    from pypdf import PdfReader
    reader=PdfReader(BytesIO(raw),strict=True)
    if reader.is_encrypted:return {'error':'encrypted_pdf','message':'Encrypted PDFs are unsupported; upload an unencrypted copy'}
    if len(reader.pages)>MAX_PDF_PAGES:return {'error':'page_limit_exceeded','message':f'PDF has {len(reader.pages)} pages; the maximum is {MAX_PDF_PAGES} pages','page_count':len(reader.pages),'page_limit':MAX_PDF_PAGES}
    sections=Sections();warnings=[];empty=[];unsupported_pages=[]
    for number,page in enumerate(reader.pages,start=1):
        content=page.get_contents()
        if content and len(content.get_data())>5*1024*1024:return {'error':'extraction_resource_limit','message':'PDF page content exceeds the extraction resource limit'}
        resources=page.get('/Resources')
        if (resources and resources.get_object().get('/XObject')) or page.get('/Annots'):
            unsupported_pages.append(number);warnings.append(f'PDF page {number} contains image/embedded graphical or annotation content; only extractable text is available. OCR is not implemented.')
        value=page.extract_text() or ''
        if not value.strip():empty.append(number);warnings.append(f'PDF page {number} has no embedded text; OCR is unavailable')
        else:sections.add(value,f'Page {number}',f'Page {number}',number)
        if sections.truncated:break
    if not sections.chunks:return {'error':'ocr_required','message':'No embedded PDF text found (scanned, image-only or blank); OCR is outside scope'}
    return sections.result(warnings,page_count=len(reader.pages),pages_without_text=empty,pages_with_unsupported_content=unsupported_pages,unsupported_content=bool(empty or unsupported_pages))


def _docx(raw):
    from io import BytesIO
    from zipfile import ZipFile
    from docx import Document
    from docx.table import Table
    with ZipFile(BytesIO(raw)) as archive:
        entries = archive.infolist()
        if (len(entries) > 1000 or sum(e.file_size for e in entries) > MAX_DOCX_EXPANDED_BYTES
            or any(e.file_size > 5*1024*1024 or e.flag_bits & 1 for e in entries)):
            return {"error": "docx_resource_limit", "message": "DOCX archive exceeds safe extraction limits or is encrypted"}
        names = [e.filename for e in entries]
        if len(set(names)) != len(names) or "word/document.xml" not in names or "[Content_Types].xml" not in names:
            raise ValueError()
        if any(".." in n.split("/") or n.startswith("/") or "\\" in n for n in names):
            raise ValueError()
        if any("vbaproject" in n.lower() or n.startswith("word/embeddings/") for n in names):
            return {"error": "unsupported_office_content", "message": "DOCX macros and embedded objects are unsupported"}
        # Reject DTD/entity declarations before python-docx parses package XML.
        for entry in entries:
            if entry.filename.endswith((".xml", ".rels")):
                xml = archive.read(entry).upper()
                if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
                    return {"error": "unsafe_xml", "message": "DOCX XML declarations are unsupported"}
    document = Document(BytesIO(raw))
    sections=Sections();heading='Body';warnings=['DOCX extraction covers body paragraphs and tables; headers, footers, text boxes and images are not extracted. Word physical page numbers require rendering; upload a PDF for page-specific questions.']
    for number,item in enumerate(document.iter_inner_content(),start=1):
        if number>10000:sections.truncated=True;break
        if isinstance(item,Table):
            if any(cell.tables for row in item.rows for cell in row.cells):warnings.append('Nested tables are not included in this text extraction; upload a PDF or separate the nested content for verification.')
            for row_number,row in enumerate(item.rows,start=1):
                sections.add(' | '.join(cell.text for cell in row.cells),f'Table {number}, row {row_number}',heading)
                if sections.truncated:break
        else:
            if item.style and item.style.name.startswith('Heading'):heading=item.text[:200]
            if item.text.strip():sections.add(item.text,f'Paragraph {number}',heading)
        if sections.truncated:break
    if not sections.chunks:return {'error':'empty_document','message':'DOCX contains no supported paragraph or table text'}
    return sections.result(warnings,unsupported_content=True,physical_pages_available=False)


if __name__ == "__main__":
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    ext = sys.argv[1]
    raw = sys.stdin.buffer.read(20_000_000 + 1)
    try:
        if len(raw) > 20_000_000: raise ValueError()
        parsed = _pdf(raw) if ext == ".pdf" else _docx(raw)
    except MemoryError:
        parsed = {"error":"extraction_resource_limit", "message":"Document exceeded parser memory limits"}
    except Exception:
        parsed = {"error": "corrupted_pdf" if ext == ".pdf" else "corrupted_docx",
                  "message": "PDF is damaged or unsupported" if ext == ".pdf" else "DOCX is malformed or unsupported"}
    sys.stdout.write(json.dumps(parsed))
