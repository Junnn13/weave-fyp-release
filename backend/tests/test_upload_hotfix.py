"""Real HTTP multipart parsing and document extraction; no external providers."""
import io
import httpx
import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject
from test_document_upload import pdf_bytes, docx_bytes, client, anyio_backend  # noqa: F401


@pytest.fixture(autouse=True)
def isolated_history(tmp_path, monkeypatch):
    monkeypatch.setenv("WEAVE_TASK_DB", str(tmp_path / "tasks.sqlite3"))


def padded_pdf(size):
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf_bytes())))
    padding = DecodedStreamObject()
    writer._add_object(padding)
    def render(count):
        padding.set_data(b' ' * count)
        output = io.BytesIO()
        writer.write(output)
        return output.getvalue()
    count = size - len(render(0))
    for _ in range(4):
        value = render(count)
        if len(value) == size:
            return value
        count += size - len(value)
    raise AssertionError('Unable to create exact-size synthetic PDF')


@pytest.mark.anyio
@pytest.mark.parametrize('size', [2535936, 5 * 1024 * 1024])
async def test_supported_pdf_size_and_browser_ownership(client, size):
    browser, app, _ = client
    response = await browser.post('/api/documents', files={'file': ('synthetic-large.pdf', padded_pdf(size), 'application/pdf')})
    assert response.status_code == 201
    receipt = response.json()
    assert receipt['size_bytes'] == size
    assert 'path' not in receipt
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost') as stranger:
        assert (await stranger.delete('/api/documents/' + receipt['id'])).status_code == 404
    assert (await browser.delete('/api/documents/' + receipt['id'])).status_code == 204
    assert (await browser.get('/api/documents')).json()['documents'] == []


@pytest.mark.anyio
async def test_docx_and_invalid_upload_recovery(client):
    browser, _, _ = client
    bad = await browser.post('/api/documents', files={'file': ('broken.pdf', b'%PDF broken synthetic', 'application/pdf')})
    assert bad.status_code == 422
    good = await browser.post('/api/documents', files={'file': ('synthetic.docx', docx_bytes(), 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')})
    assert good.status_code == 201
    assert (await browser.delete('/api/documents/' + good.json()['id'])).status_code == 204
