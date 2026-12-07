import os
import shutil
import subprocess
import threading
from contextlib import closing
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image
from pypdfium2 import PdfDocument, PdfiumError

_PDF_RENDER_LOCK = threading.Lock()
_WORD_READ_LOCK = threading.Lock()


def jpeg_for_ocr(image: Image.Image) -> bytes:
    image.thumbnail((2200, 2400), Image.Resampling.LANCZOS)
    if "A" in image.getbands() or "transparency" in image.info:
        alpha = image.convert("RGBA")
        white = Image.new("RGB", alpha.size, "white")
        white.paste(alpha, mask=alpha.getchannel("A"))
        image = white
    else:
        image = image.convert("RGB")
    output = BytesIO()
    image.save(output, format="JPEG", quality=90)
    return output.getvalue()


def render_pdf_pages(data: bytes, indices: list[int]) -> dict[int, bytes]:
    try:
        # PDFium requires process-wide synchronization across callers.
        with _PDF_RENDER_LOCK, closing(PdfDocument(data)) as document:
            images = {}
            for index in indices:
                with closing(document[index]) as page:
                    width, height = page.get_size()
                    if width <= 0 or height <= 0:
                        raise ValueError("PDF 页尺寸无效，请重新导出文件。")
                    scale = min(3, 2400 / max(width, height))
                    with closing(page.render(scale=scale)) as bitmap:
                        images[index] = jpeg_for_ocr(bitmap.to_pil())
            return images
    except (PdfiumError, OSError, RuntimeError) as exc:
        raise ValueError("无法渲染扫描版 PDF。请重新导出，或上传每页清晰截图。") from exc


def old_word_text(data: bytes) -> str:
    if not data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        raise ValueError("文件不是标准的旧版 DOC。请用 Word 另存为 DOCX 后上传。")

    with TemporaryDirectory(prefix="perfectinterview-doc-") as temporary:
        folder = Path(temporary)
        source = folder / "resume.doc"
        source.write_bytes(data)
        office = shutil.which("soffice") or shutil.which("libreoffice")
        if office:
            try:
                subprocess.run(
                    [office, f"-env:UserInstallation={(folder / 'profile').as_uri()}",
                     "--headless", "--convert-to", "txt:Text (encoded):UTF8",
                     "--outdir", str(folder), str(source)],
                    timeout=25,
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                return (folder / "resume.txt").read_text(encoding="utf-8-sig")
            except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
                if os.name != "nt":
                    raise ValueError("无法打开旧版 DOC。请另存为 DOCX 后上传。") from None
        if os.name == "nt":
            return _read_with_word(source)
    raise ValueError("旧版 DOC 需要 Microsoft Word 或 LibreOffice。请另存为 DOCX 后上传。")


def _read_with_word(source: Path) -> str:
    import pythoncom
    from win32com.client import DispatchEx

    with _WORD_READ_LOCK:
        pythoncom.CoInitialize()
        word = None
        document = None
        update_links = None
        try:
            word = DispatchEx("Word.Application")
            word.Visible = False
            word.DisplayAlerts = 0
            word.AutomationSecurity = 3
            update_links = word.Options.UpdateLinksAtOpen
            word.Options.UpdateLinksAtOpen = False
            document = word.Documents.Open(
                str(source), ConfirmConversions=False, ReadOnly=True,
                AddToRecentFiles=False, Visible=False, NoEncodingDialog=True,
                PasswordDocument="", PasswordTemplate="",
            )
            return document.Content.Text.replace("\x07", " ").replace("\v", "\n")
        except pythoncom.com_error as exc:
            raise ValueError("无法打开旧版 DOC。请确认文件未加密，或用 Word 另存为 DOCX 后上传。") from exc
        finally:
            try:
                try:
                    if document is not None:
                        document.Close(SaveChanges=0)
                finally:
                    if word is not None:
                        if update_links is not None:
                            word.Options.UpdateLinksAtOpen = update_links
                        word.Quit(SaveChanges=0)
            finally:
                pythoncom.CoUninitialize()
