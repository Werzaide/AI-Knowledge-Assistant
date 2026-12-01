import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

from docx import Document
from pypdf import PdfReader

MAX_BYTES = 10 * 1024 * 1024
MAX_CHARS = 500_000
MAX_PAGES = 150
MAX_CHUNKS = 800


@dataclass(frozen=True)
class Chunk:
    page: int | None
    text: str


def extract(filename: str, data: bytes) -> list[tuple[int | None, str]]:
    if not data or len(data) > MAX_BYTES:
        raise ValueError('Files must be between 1 byte and 10 MiB.')
    suffix = Path(filename).suffix.lower()
    if suffix in {'.txt', '.md'}:
        pages = [(None, data.decode('utf-8-sig'))]
    elif suffix == '.pdf':
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted or len(reader.pages) > MAX_PAGES:
            raise ValueError('Encrypted PDFs and PDFs over 150 pages are not supported.')
        pages = []
        total = 0
        for index, page in enumerate(reader.pages, 1):
            value = page.extract_text() or ''
            total += len(value)
            if total > MAX_CHARS:
                raise ValueError('Document exceeds the text limit.')
            pages.append((index, value))
    elif suffix == '.docx':
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 40 * 1024 * 1024:
                raise ValueError('Expanded DOCX exceeds 40 MiB.')
        document = Document(io.BytesIO(data))
        paragraphs = [p.text for p in document.paragraphs]
        for table in document.tables:
            paragraphs.extend(' | '.join(cell.text for cell in row.cells) for row in table.rows)
        pages = [(None, '\n'.join(paragraphs))]
    else:
        raise ValueError('Supported formats: PDF, DOCX, TXT and Markdown.')
    if sum(len(text) for _, text in pages) > MAX_CHARS:
        raise ValueError('Document exceeds the text limit.')
    if not any(text.strip() for _, text in pages):
        raise ValueError('No readable text found. Scanned PDFs require OCR first.')
    return pages


def chunk_pages(pages: list[tuple[int | None, str]], size: int = 180, overlap: int = 35) -> list[Chunk]:
    if not 0 <= overlap < size:
        raise ValueError('Overlap must be smaller than chunk size.')
    chunks = []
    for page, text in pages:
        words = re.findall(r'\S+', text)
        for start in range(0, len(words), size - overlap):
            stop = min(start + size, len(words))
            chunks.append(Chunk(page, ' '.join(words[start:stop])))
            if len(chunks) > MAX_CHUNKS:
                raise ValueError('Document produces too many chunks.')
            if stop == len(words):
                break
    return chunks
