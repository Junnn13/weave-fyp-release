"""20 decimal MB, multipart overhead and resource-boundary regression tests."""
import io
from pathlib import Path
import time
import zipfile
import pytest
from app.agents.document_binary import extract_binary
from app.agents.document_extraction import LocalFileExtractor
from app.services.document_storage import DocumentStorage, UploadError
from test_upload_hotfix import padded_pdf
from test_document_upload import docx_bytes

LIMIT = 20_000_000

@pytest.mark.parametrize('size', [LIMIT-1, LIMIT])
def test_exact_capacity_through_storage_and_extraction(tmp_path, size):
    store = DocumentStorage(tmp_path)
    receipt = store.save('a'*64, 'terms.txt','text/plain', b'x'*size)
    provided = store.resolve('a'*64,[receipt['id']])[0]
    extracted = LocalFileExtractor(tmp_path).extract(provided)
    assert extracted.source.truncated
    assert len(extracted.source.extracted_text) == 200_000


def test_over_limit_rejected(tmp_path):
    with pytest.raises(UploadError) as failure:
        DocumentStorage(tmp_path).save('a'*64,'terms.txt','text/plain',b'x'*(LIMIT+1))
    assert failure.value.code == 'file_too_large'


def padded_docx(size):
    def render(count):
        source = io.BytesIO(docx_bytes())
        with zipfile.ZipFile(source, 'a', compression=zipfile.ZIP_STORED) as archive:
            for i in range(4): archive.writestr(f'padding/{i}.bin', b'x'*4_900_000)
            archive.writestr('padding/end.bin', b'x'*count)
        return source.getvalue()
    raw = render(size-len(render(0)))
    assert len(raw) == size
    return raw

@pytest.mark.parametrize('ext,make', [('.pdf',padded_pdf),('.docx',padded_docx)])
def test_20mb_binary_safe_extraction(ext,make):
    raw = make(LIMIT)
    before = time.monotonic()
    result = extract_binary(raw,ext)
    assert '30 days' in result['text']
    assert time.monotonic()-before < 8


def test_capacity_constants_aligned():
    from app.services.document_storage import MAX_UPLOAD_BYTES
    from app.agents.document_extraction import MAX_FILE_SIZE_BYTES
    from app.api.request_limits import MAX_REQUEST_BYTES
    assert MAX_UPLOAD_BYTES == MAX_FILE_SIZE_BYTES == LIMIT
    assert MAX_REQUEST_BYTES >= LIMIT + 65536
    frontend = Path(__file__).resolve().parents[2]/'frontend/lib/document-limits.ts'
    assert '20_000_000' in frontend.read_text()
