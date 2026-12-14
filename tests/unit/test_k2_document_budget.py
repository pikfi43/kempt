import zipfile
from unittest.mock import Mock

import pypdf
import pytest

from kempt.core import document_meta


@pytest.mark.parametrize("extension", [".pdf", ".docx"])
def test_file_over_limit_is_not_submitted_to_parser(tmp_path, extension, monkeypatch):
    path = tmp_path / ("sample" + extension)
    path.write_bytes(b"ordinary preview sample")
    probe = Mock(side_effect=ValueError("instrumented parser"))
    monkeypatch.setattr(document_meta, "MAX_DOCUMENT_BYTES", 8, raising=False)
    monkeypatch.setattr(pypdf, "PdfReader", probe)
    monkeypatch.setattr(zipfile, "is_zipfile", lambda _: True)
    monkeypatch.setattr(zipfile, "ZipFile", probe)
    assert document_meta.extract_document_metadata(path) is None
    probe.assert_not_called()
