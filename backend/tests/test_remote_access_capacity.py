"""A permitted synthetic 6.74 MB DOCX retains all original parser protections."""
import io
import zipfile
from app.services.document_storage import DocumentStorage,MAX_UPLOAD_BYTES
from test_document_upload import docx_bytes
from app.agents.document_binary import extract_binary


def synthetic_docx(size=6_740_000):
    def render(count):
        data=io.BytesIO(docx_bytes())
        with zipfile.ZipFile(data,'a',compression=zipfile.ZIP_STORED) as archive:
            archive.writestr('padding/part-one.bin',b'x'*3_000_000)
            archive.writestr('padding/part-two.bin',b'x'*count)
        return data.getvalue()
    raw=render(size-len(render(0)))
    assert len(raw)==size
    return raw


def test_permitted_674mb_docx_storage_and_parser(tmp_path):
    raw=synthetic_docx()
    assert len(raw)==6_740_000 < MAX_UPLOAD_BYTES==20_000_000
    result=extract_binary(raw,'.docx')
    assert '30 days' in result['text']
    store=DocumentStorage(tmp_path)
    receipt=store.save('a'*64,'synthetic-674mb.docx',None,raw)
    assert receipt['size_bytes']==6_740_000
    assert len(store.resolve('a'*64,[receipt['id']]))==1
    store.delete('a'*64,receipt['id'])
    assert store.list('a'*64)==[]
