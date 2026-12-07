import asyncio
import re
from collections.abc import Awaitable, Callable
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml.ns import qn
from PIL import Image, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.services.intake.resume_render import jpeg_for_ocr, old_word_text, render_pdf_pages

MAX_RESUME_BYTES = 20 * 1024 * 1024
MAX_PAGES = 12
MAX_IMAGE_PIXELS = 50_000_000
IMAGE_SUFFIXES = {
    ".jpg", ".jpeg", ".jpe", ".png", ".webp", ".bmp", ".gif",
    ".tif", ".tiff", ".heic", ".heif", ".avif",
}
TEXT_SUFFIXES = {".txt", ".md", ".csv", ".json"}

register_heif_opener(thumbnails=False)


class DocumentTextExtractor:
    def __init__(self, read_image: Callable[[bytes], Awaitable[str]]) -> None:
        self.read_image = read_image

    async def extract(self, filename: str, content_type: str, file_bytes: bytes) -> tuple[str, list[str]]:
        if not file_bytes:
            raise ValueError("上传文件为空。")
        if len(file_bytes) > MAX_RESUME_BYTES:
            raise ValueError("单份简历最大支持 20 MB。")

        parts = await asyncio.to_thread(self._read, filename, content_type, file_bytes)
        semaphore = asyncio.Semaphore(3)

        async def read(part: str | bytes) -> str:
            if isinstance(part, str):
                return part
            async with semaphore:
                return await self.read_image(part)

        texts = await asyncio.gather(*(read(part) for part in parts), return_exceptions=True)
        for value in texts:
            if isinstance(value, BaseException):
                raise value
        text = self._normalize("\n\n".join(value for value in texts if isinstance(value, str)))
        if not re.search(r"[^\W_]", text):
            raise ValueError("没有读到简历文字。请上传清晰的原图、可选中文字的 PDF，或 Word 文件。")

        warnings = []
        ocr_count = sum(isinstance(part, bytes) for part in parts)
        if ocr_count:
            warnings.append(f"已用 OCR 识别 {ocr_count} 张图像，请核对公司名、技术名词和数字。")
        if len(text) > 24_000:
            warnings.append("简历较长，分析使用了前 24,000 个字符。")
        return text[:24_000], warnings

    def _read(self, filename: str, content_type: str, data: bytes) -> list[str | bytes]:
        suffix = Path(filename).suffix.lower()
        mime = content_type.partition(";")[0].strip().lower()
        if suffix in IMAGE_SUFFIXES or mime.startswith("image/"):
            return self._image_parts(data)
        if suffix == ".pdf" or mime == "application/pdf":
            return self._pdf_parts(data)
        if suffix == ".docx" or mime == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
            return self._docx_parts(data)
        if suffix == ".doc":
            return [old_word_text(data)]
        if suffix in TEXT_SUFFIXES or mime.startswith("text/") or not suffix:
            for encoding in ("utf-8-sig", "gb18030"):
                try:
                    return [data.decode(encoding)]
                except UnicodeDecodeError:
                    continue
            raise ValueError("无法读取文本编码。请转存为 UTF-8 后再上传。")
        raise ValueError("请选择 PDF、DOCX、DOC、PNG、JPEG、WEBP、BMP、GIF、TIFF、HEIC、AVIF 或纯文本简历。")

    def _pdf_parts(self, data: bytes) -> list[str | bytes]:
        try:
            reader = PdfReader(BytesIO(data))
            if reader.is_encrypted:
                raise ValueError("PDF 已加密。请解锁后重新上传。")
            if len(reader.pages) > MAX_PAGES:
                raise ValueError(f"请上传不超过 {MAX_PAGES} 页的简历 PDF。")
            parts = [(page.extract_text() or "").strip() for page in reader.pages]
        except (PyPdfError, TypeError, IndexError, OSError) as exc:
            raise ValueError("无法读取该 PDF。请使用原始文件重新导出再上传。") from exc

        scanned = [
            index for index, text in enumerate(parts)
            if len(re.findall(r"[^\W_]", text)) < 24 or text.count("\ufffd") > 5 or "(cid:" in text
        ]
        rendered = render_pdf_pages(data, scanned) if scanned else {}
        return [rendered.get(index, text) for index, text in enumerate(parts)]

    def _docx_parts(self, data: bytes) -> list[str | bytes]:
        try:
            with ZipFile(BytesIO(data)) as archive:
                if sum(item.file_size for item in archive.infolist()) > 80 * 1024 * 1024:
                    raise ValueError("Word 文件解压后的体积过大，请压缩文档中的图片。")
            document = Document(BytesIO(data))
        except (BadZipFile, PackageNotFoundError, OSError, KeyError, TypeError) as exc:
            raise ValueError("无法读取该 Word 文件。请另存为 DOCX 后重新上传。") from exc

        paragraphs = []
        paragraph_tag = qn("w:p")
        for paragraph in document.element.body.iter(paragraph_tag):
            line = []
            for element in paragraph.iter(qn("w:t"), qn("w:tab"), qn("w:br")):
                if next(element.iterancestors(tag=paragraph_tag), None) is paragraph:
                    line.append(element.text or "" if element.tag == qn("w:t") else " ")
            if line:
                paragraphs.append("".join(line))
        text = "\n".join(paragraphs).strip()
        if len(re.findall(r"[^\W_]", text)) >= 24 or not document.inline_shapes:
            return [text]

        images = []
        for part in document.part.related_parts.values():
            if part.content_type.startswith("image/"):
                images.extend(self._image_parts(part.blob))
                if len(images) > MAX_PAGES:
                    raise ValueError("请将 Word 简历里的扫描页分成不超过 12 张的文件。")
        return [text, *images]

    def _image_parts(self, data: bytes) -> list[bytes]:
        images = []
        try:
            with Image.open(BytesIO(data)) as source:
                frames = source.n_frames if source.format == "TIFF" else 1
                if frames > MAX_PAGES:
                    raise ValueError(f"请上传不超过 {MAX_PAGES} 页的图片。")
                for index in range(frames):
                    source.seek(index)
                    if source.width * source.height > MAX_IMAGE_PIXELS:
                        raise ValueError("图片像素过大。请压缩图片或分成多页后上传。")
                    image = ImageOps.exif_transpose(source)
                    width, height = image.size
                    tile_height = max(1200, round(width * 1.65))
                    if height <= tile_height * 1.22:
                        images.append(jpeg_for_ocr(image))
                    else:
                        step = tile_height - min(96, tile_height // 10)
                        for top in range(0, height, step):
                            bottom = min(height, top + tile_height)
                            images.append(jpeg_for_ocr(image.crop((0, top, width, bottom))))
                            if bottom == height:
                                break
                            if len(images) >= MAX_PAGES:
                                raise ValueError("图片过长，请按页分开上传。")
                    if len(images) > MAX_PAGES:
                        raise ValueError("图片页数过多，请分开上传。")
        except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
            raise ValueError("无法读取该图片。请尝试导出为 PNG、JPEG 或 WEBP。") from exc
        return images

    @staticmethod
    def _normalize(text: str) -> str:
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
        text = re.sub(r"[ \t]+", " ", text)
        return re.sub(r"\n{3,}", "\n\n", text).strip()
