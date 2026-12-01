"""Document to Markdown converter using Microsoft MarkItDown."""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from typing import BinaryIO

try:
    from markitdown import MarkItDown
    MARKITDOWN_AVAILABLE = True
except ImportError:
    MARKITDOWN_AVAILABLE = False

from guardian_runtime.finops.token_counter import count_tokens
from guardian_runtime.optimizer.models import ConversionResult


class DocumentConverter:
    """Converts PDF/DOCX/XLSX and other files to Markdown to save LLM tokens."""

    SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".doc", ".pptx", ".xlsx", ".xls", ".html", ".htm", ".txt", ".md"}

    def __init__(self, enable_cache: bool = True) -> None:
        if not MARKITDOWN_AVAILABLE:
            raise ImportError(
                "markitdown is not installed. Run: pip install guardian-runtime[optimizer]"
            )
        self.md = MarkItDown()
        self.enable_cache = enable_cache
        self._cache: dict[str, ConversionResult] = {}

    @staticmethod
    def _hash_file(path: Path) -> str | None:
        """Compute SHA-256 hex digest of a file, returning None if unreadable."""
        try:
            digest = hashlib.sha256()
            with path.open("rb") as fh:
                for chunk in iter(lambda: fh.read(65536), b""):
                    digest.update(chunk)
            return digest.hexdigest()
        except OSError:
            return None

    def convert(self, path: str | Path) -> ConversionResult:
        """Convert a local file to markdown."""
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {path}")

        file_hash = self._hash_file(path) if self.enable_cache else None
        if file_hash is not None and file_hash in self._cache:
            return self._cache[file_hash]

        size = path.stat().st_size
        extension = path.suffix.lower().lstrip(".")

        try:
            result = self.md.convert(str(path))
            content = result.text_content
        except Exception as e:
            raise RuntimeError(f"MarkItDown conversion failed: {e}") from e

        tokens = count_tokens(content)
        conversion_result = ConversionResult(
            markdown=content,
            original_size_bytes=size,
            markdown_tokens=tokens,
            format_detected=extension,
            warnings=[],
        )
        if file_hash is not None:
            self._cache[file_hash] = conversion_result
        return conversion_result

    def convert_stream(self, stream: BinaryIO, filename: str) -> ConversionResult:
        """Convert from an open file stream (writes temp file for MarkItDown)."""
        suffix = Path(filename).suffix or ".bin"
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                tmp.write(stream.read())
                tmp_path = tmp.name
            return self.convert(tmp_path)
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)
