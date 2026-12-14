import pytest

from kempt.core.utils.hashing import hash_bytes_blake3, hash_file_blake3


@pytest.mark.parametrize("chunk", [0, -1])
def test_invalid_chunk_is_rejected(tmp_path, chunk):
    src = tmp_path / "data"
    src.write_bytes(b"ordinary content")
    with pytest.raises(ValueError, match="positive"):
        hash_file_blake3(src, chunk_size=chunk)
    assert hash_file_blake3(src, chunk_size=3) == hash_bytes_blake3(src.read_bytes())
