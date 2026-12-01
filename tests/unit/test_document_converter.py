"""Unit tests for DocumentConverter."""
from unittest.mock import MagicMock, patch

import pytest


@patch("guardian_runtime.optimizer.document_converter.MARKITDOWN_AVAILABLE", True)
def test_convert_document_raises_if_not_found():
    import guardian_runtime.optimizer.document_converter as dc
    dc.MarkItDown = MagicMock()
    
    converter = dc.DocumentConverter()
    with pytest.raises(FileNotFoundError):
        converter.convert("does_not_exist.pdf")
        
    del dc.MarkItDown

@patch("guardian_runtime.optimizer.document_converter.MARKITDOWN_AVAILABLE", True)
@patch("pathlib.Path.exists", return_value=True)
@patch("pathlib.Path.stat")
def test_convert_document_success(mock_stat, mock_exists):
    # We must patch MarkItDown inside the module since it wasn't imported
    # due to the ImportError in reality.
    mock_stat.return_value.st_size = 1024
    
    mock_md_instance = MagicMock()
    mock_result = MagicMock()
    mock_result.text_content = "# Mocked Markdown Content"
    mock_md_instance.convert.return_value = mock_result
    
    # Temporarily inject the mock class into the module
    import guardian_runtime.optimizer.document_converter as dc
    dc.MarkItDown = MagicMock(return_value=mock_md_instance)

    converter = dc.DocumentConverter()
    
    # We mock path ops so "dummy.pdf" is technically found
    result = converter.convert("dummy.pdf")
    
    assert result.markdown == "# Mocked Markdown Content"
    assert result.original_size_bytes == 1024
    assert result.markdown_tokens > 0
    assert result.format_detected == "pdf"
    
    # Cleanup
    del dc.MarkItDown


@patch("guardian_runtime.optimizer.document_converter.MARKITDOWN_AVAILABLE", True)
def test_convert_real_txt_and_md_uses_sha256_cache(tmp_path):
    import guardian_runtime.optimizer.document_converter as dc

    mock_md_instance = MagicMock()
    mock_result = MagicMock()
    mock_result.text_content = "# Hello\n\nBody text"
    mock_md_instance.convert.return_value = mock_result
    dc.MarkItDown = MagicMock(return_value=mock_md_instance)

    try:
        file_a = tmp_path / "doc_a.md"
        file_b = tmp_path / "doc_b.txt"
        file_a.write_text("# Hello\n\nBody text", encoding="utf-8")
        file_b.write_text("# Hello\n\nBody text", encoding="utf-8")

        converter = dc.DocumentConverter()
        res_a = converter.convert(file_a)
        res_b = converter.convert(file_b)

        assert res_a.markdown == "# Hello\n\nBody text"
        assert res_b is res_a
        assert mock_md_instance.convert.call_count == 1
    finally:
        del dc.MarkItDown


@patch("guardian_runtime.optimizer.document_converter.MARKITDOWN_AVAILABLE", True)
def test_convert_stream_cleans_up_temp_file_on_error():
    import io
    import os

    import guardian_runtime.optimizer.document_converter as dc

    captured_paths = []

    def failing_convert(path):
        captured_paths.append(path)
        raise ValueError("boom")

    mock_md_instance = MagicMock()
    mock_md_instance.convert.side_effect = failing_convert
    dc.MarkItDown = MagicMock(return_value=mock_md_instance)

    try:
        converter = dc.DocumentConverter()
        with pytest.raises(RuntimeError, match="MarkItDown conversion failed"):
            converter.convert_stream(io.BytesIO(b"sample content"), "sample.txt")

        assert len(captured_paths) == 1
        assert not os.path.exists(captured_paths[0])
    finally:
        del dc.MarkItDown
