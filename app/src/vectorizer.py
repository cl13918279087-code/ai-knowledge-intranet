"""
vectorizer.py — 多格式文档向量化模块
支持: PDF / DOCX / DOC / MD / TXT / XLSX / XLS / PPTX / 图片(OCR)

⚠️ DOCUMENTS_DIR / CHUNK_SIZE / CHUNK_OVERLAP / COLLECTION_NAME
    统一从 config 导入，避免重复定义
"""
import re
import hashlib
import logging
import sys
from pathlib import Path
from typing import Any, List, Tuple

sys.path.insert(0, str(Path(__file__).parent))
from config import DOCUMENTS_DIR, COLLECTION_NAME, CHUNK_SIZE, CHUNK_OVERLAP

logger = logging.getLogger("vectorizer")

# ── 1. 文本提取 ────────────────────────────────────────────────

def extract_text_from_pdf(path: Path) -> str:
    """PyMuPDF 提取 PDF 文本"""
    import fitz
    texts = []
    with fitz.open(path) as doc:
        for page in doc:
            t = page.get_text("text").strip()
            if t:
                texts.append(t)
    return "\n".join(texts)


def extract_text_from_docx(path: Path) -> str:
    """python-docx 提取 Word 文本"""
    from docx import Document
    doc = Document(str(path))
    parts = []
    for para in doc.paragraphs:
        t = para.text.strip()
        if t:
            parts.append(t)
    # 表格
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def extract_text_from_doc(path: Path) -> str:
    """antiword 提取旧版 .doc（纯文本）"""
    import subprocess
    try:
        result = subprocess.run(
            ["antiword", str(path)],
            capture_output=True, text=True, timeout=30,
            encoding="utf-8", errors="replace",
        )
        return result.stdout.strip()
    except FileNotFoundError:
        logger.warning("antiword 未安装，.doc 文件将只提取纯文本片段")
        # fallback: 读前 1KB 看有没有可读文本
        raw = path.read_bytes()[:2048]
        text = raw.decode("latin-1", errors="ignore")
        clean = re.sub(r'[\x00-\x08\x0e-\x1f]', ' ', text)
        return clean.strip()


def extract_text_from_xlsx(path: Path) -> str:
    """openpyxl 提取 Excel 文本，支持新版/旧版格式，失败则降级为 zipfile 直读"""
    import openpyxl
    try:
        parts = []
        wb = openpyxl.load_workbook(path, data_only=True)
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            parts.append(f"=== {sheet_name} ===")
            for row in ws.iter_rows(values_only=True):
                cells = [str(c) for c in row if c is not None and str(c).strip()]
                if cells:
                    parts.append(" | ".join(cells))
        return "\n".join(parts)
    except Exception as e:
        # openpyxl 解析失败时，降级为直接读 zip 内的 sheet1.xml
        import zipfile, xml.etree.ElementTree as ET
        try:
            with zipfile.ZipFile(path) as z:
                with z.open("xl/worksheets/sheet1.xml") as f:
                    tree = ET.parse(f)  # noqa: S314
                    root = tree.getroot()
                    ns = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}  # noqa: F841
                    texts = []
                    for elem in root.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t"):
                        if elem.text and elem.text.strip():
                            texts.append(elem.text.strip())
                    return " ".join(texts)
        except Exception:
            raise RuntimeError(f"xlsx 解析失败（openpyxl: {e}，zip fallback 也失败）") from None


def extract_text_from_xls(path: Path) -> str:
    """旧版 .xls（Excel 97-2003 二进制）。

    openpyxl 只支持 xlsx（zip+XML），对二进制 .xls 一定会抛异常；把它挂在
    xlsx 提取器上，等于宣称支持却对每个 .xls 文件必然失败，而且报错写成
    "xlsx 解析失败"，运维根本看不出是格式问题。这里改成显式区分：
    有 xlrd 就解析，没有就给出可执行的处理办法。
    """
    try:
        import xlrd
    except ImportError:
        raise ValueError(
            "旧版 .xls（Excel 97-2003 二进制）需要 xlrd 才能解析；"
            "当前环境未安装。请在 Excel 中另存为 .xlsx 后重新上传。"
        ) from None

    parts: List[str] = []
    book: Any = xlrd.open_workbook(str(path))
    for sheet in book.sheets():
        parts.append(f"=== {sheet.name} ===")
        for row_idx in range(sheet.nrows):
            cells = [str(v).strip() for v in sheet.row_values(row_idx) if str(v).strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def extract_text_from_pptx(path: Path) -> str:
    """python-pptx 提取 PPT 文本"""
    from pptx import Presentation
    prs = Presentation(str(path))
    parts = []
    for i, slide in enumerate(prs.slides, 1):
        slide_texts = []
        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text.strip():
                slide_texts.append(shape.text.strip())
        if slide_texts:
            parts.append(f"=== Slide {i} ===")
            parts.append(" | ".join(slide_texts))
    return "\n".join(parts)


def extract_text_from_markdown(path: Path) -> str:
    """直接读取 MD 文件"""
    content = path.read_text(encoding="utf-8")
    # 去掉 markdow 语法糖（标题、链接等），保留正文
    lines = content.splitlines()
    cleaned = []
    for line in lines:
        line = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', line)  # 删除 ![alt](url)
        # [text](url) → text，使用捕获组
        line = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', line)
        # 标题标记必须锚定行首：不锚定的话正文里的 "C# 语言" 会被剪成
        # "C语言"、"见 # 3 节" 会被剪成 "见 3 节"，正文被悄悄改坏。
        line = re.sub(r'^\s{0,3}#{1,6}\s+', '', line)
        # 强调符号只清真正的标记：反引号/星号/成对波浪号。
        # 下划线不能见一个删一个——"user_id""snake_case" 这类标识符会被
        # 抹成 "userid""snakecase"，技术类文档的关键词检索直接失效。
        line = re.sub(r'[*`]+', '', line)
        line = re.sub(r'~~', '', line)
        line = re.sub(r'(?<![0-9A-Za-z])_+|_+(?![0-9A-Za-z])', '', line)
        line = line.strip()
        if line:
            cleaned.append(line)
    return "\n".join(cleaned)


def extract_text_from_txt(path: Path) -> str:
    """纯文本文件"""
    # 尝试 UTF-8，失败则用 GBK
    try:
        return path.read_text(encoding="utf-8").strip()
    except UnicodeDecodeError:
        try:
            return path.read_text(encoding="gbk").strip()
        except UnicodeDecodeError:
            return path.read_bytes().decode("latin-1", errors="ignore").strip()


def extract_text_from_image(path: Path) -> str:
    """图片 OCR（需要 tesseract）

    超大图片（>10M像素）先缩小再 OCR，避免 tesseract 返回空。
    """
    MAX_PIXELS = 10_000_000  # 4000×2500
    try:
        from PIL import Image
        import pytesseract
        img: Any = Image.open(path)
        # RGBA → RGB（tesseract 不支持 RGBA）
        if img.mode == 'RGBA':
            img = img.convert('RGB')
        w, h = img.size
        if w * h > MAX_PIXELS:
            scale = (MAX_PIXELS / (w * h)) ** 0.5
            new_w, new_h = int(w * scale), int(h * scale)
            img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
            logger.info(f"OCR 图片过大({w}×{h})，缩至 {new_w}×{new_h}")
        text = pytesseract.image_to_string(img, lang="chi_sim+eng")
        return text.strip()
    except ImportError:
        logger.warning("pytesseract 未安装，图片 OCR 跳过")
        return ""
    except Exception as e:
        logger.warning(f"OCR 失败: {e}")
        return ""


# ── 2. 主调度 ──────────────────────────────────────────────────

EXTRACTORS = {
    ".pdf":  extract_text_from_pdf,
    ".docx": extract_text_from_docx,
    ".doc":  extract_text_from_doc,
    ".md":   extract_text_from_markdown,
    ".txt":  extract_text_from_txt,
    ".xlsx": extract_text_from_xlsx,
    ".xls":  extract_text_from_xls,
    ".pptx": extract_text_from_pptx,
    ".png":  extract_text_from_image,
    ".jpg":  extract_text_from_image,
    ".jpeg": extract_text_from_image,
    ".gif":  extract_text_from_image,
    ".bmp":  extract_text_from_image,
    ".webp": extract_text_from_image,
}


def extract_text(path: Path) -> Tuple[str, str]:
    """返回 (纯文本, 文件类型标签)"""
    ext = path.suffix.lower()
    extractor = EXTRACTORS.get(ext)
    if not extractor:
        raise ValueError(f"不支持的文件格式: {ext}")
    text = extractor(path)
    type_label = ext.upper().lstrip(".")
    return text, type_label


# ── 3. 分块 ────────────────────────────────────────────────────

def chunk_text(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> List[str]:
    if not text:
        return []
    # 重叠必须小于块长：否则步进量 <= 0，while 永远不结束，上传任务会卡在
    # running 且没有任何日志（调用方还在等它返回）。
    if chunk_size <= 0 or overlap < 0 or overlap >= chunk_size:
        raise ValueError(
            "chunk_size 必须为正且 overlap 必须小于 chunk_size："
            f"chunk_size={chunk_size}, overlap={overlap}"
        )
    chunks = []
    start = 0
    while start < len(text):
        end = start + chunk_size
        chunk = text[start:end]
        if chunk.strip():
            chunks.append(chunk.strip())
        start += chunk_size - overlap
    return chunks


# ── 4. 向量化入库 ─────────────────────────────────────────────

def _purge_source_chunks(client, filename: str) -> int:
    """删除某文档的全部旧块，返回删除条数。

    必须带 `source` 过滤：旧实现用 `scroll_filter=None` 把整库分页扫一遍
    （还要 with_payload）再在本地挑 source 匹配的，单次上传的代价是 O(全库)，
    语料一多万次上传就是灾难。
    """
    from qdrant_client import models

    source_filter = models.Filter(
        must=[models.FieldCondition(key="source", match=models.MatchValue(value=filename))]
    )
    deleted = 0
    offset = None
    while True:
        results, offset = client.scroll(
            collection_name=COLLECTION_NAME,
            scroll_filter=source_filter,
            limit=200,
            offset=offset,
            with_payload=False,
            with_vectors=False,
        )
        to_delete = [rec.id for rec in results]
        if to_delete:
            client.delete(collection_name=COLLECTION_NAME, points_selector=to_delete)
            deleted += len(to_delete)
        if offset is None or not results:
            break
    return deleted


def vectorize_file(filename: str, original_name: str | None = None, classification: str | None = None, owner: str | None = None) -> dict:
    """
    Vectorize a single file, return statistics.
    Idempotent: re-upload deletes old chunks first, then re-inserts.
    """
    if original_name is None:
        original_name = filename
    fpath = DOCUMENTS_DIR / filename
    if not fpath.exists():
        raise FileNotFoundError(f"文件不存在: {filename}")

    # 提取文本
    import time
    t0 = time.time()
    logger.info(f"[Vectorizer] 开始处理: {filename}")
    print(f"[vectorize_file] [{filename}] START extract_text", flush=True)
    text, type_label = extract_text(fpath)
    print(f"[vectorize_file] [{filename}] extract_text done, chars={len(text)}, took={time.time()-t0:.1f}s", flush=True)
    if not text:
        logger.warning(f"[Vectorizer] {filename} 提取不到文本，内容可能为空")
        # 旧块必须一起清掉：重传同名文件、这次却提取不到文本（被换成扫描件或
        # 加了密码的 PDF）时，若直接返回，库里留着上一版内容——接口报 empty，
        # 检索却继续命中旧版本，用户以为文件已更新，拿到的却是旧答案。
        from model_cache import get_qdrant_client as _get_client

        removed = _purge_source_chunks(_get_client(), filename)
        logger.info(f"[Vectorizer] {filename} 无可用文本，已清理旧块 {removed} 个")
        return {"filename": filename, "status": "empty", "chunks": 0, "deleted_old": removed}

    # 分块
    t1 = time.time()
    chunks = chunk_text(text)
    print(f"[vectorize_file] [{filename}] chunk_text done, chunks={len(chunks)}, took={time.time()-t1:.1f}s", flush=True)
    logger.info(f"[Vectorizer] {filename} → {len(chunks)} chunks, {len(text)} 字符")

    # 加载模型（使用共享缓存避免重复加载 470MB 模型）
    # 必须用扁平导入，与 api_server/retrieval 保持一致；
    # 写成 src.model_cache 会让同一模块被加载两份，模型缓存各存一份（470MB × 2）
    from model_cache import get_embedding_model, get_qdrant_client
    from qdrant_client.models import PointStruct

    t2 = time.time()
    embed_model = get_embedding_model()
    print(f"[vectorize_file] [{filename}] embedding model loaded, took={time.time()-t2:.1f}s", flush=True)
    client = get_qdrant_client()

    # ── 软删除旧版本 ──────────────────────────────────────────
    deleted = _purge_source_chunks(client, filename)
    logger.info(f"[Vectorizer] 删除旧版本: {deleted} chunks")

    # ── 批量 Upsert ──────────────────────────────────────────
    # 每个块携带分类与 ACL 标记，检索前据此过滤。
    from acl import ingest_metadata

    try:
        acl_metadata = ingest_metadata(classification=classification, owner=owner)
    except PermissionError:
        # 上传者无权设置该密级：降级到其自身可授范围上限，并记录。
        from security_policy import ROLE_UPLOAD_CEILING
        from acl import current_or_given

        principal = current_or_given()
        ceiling = ROLE_UPLOAD_CEILING[principal.role] if principal else "internal"
        acl_metadata = ingest_metadata(classification=ceiling, owner=owner)
        print(
            f"[vectorize_file] 分类降级：请求 {classification} → {ceiling}",
            flush=True,
        )

    points_batch = []
    for i, chunk in enumerate(chunks):
        chunk_hash = hashlib.md5(f"{filename}_{i}_{chunk[:80]}".encode()).hexdigest()  # noqa: S324
        point = PointStruct(
            id=chunk_hash,
            vector=embed_model.encode(chunk).tolist(),
            payload={
                "text": chunk,
                "source": filename,
                "doc_title": original_name,
                "chunk_id": i,
                "total_chunks": len(chunks),
                "file_type": type_label,
                "ocr": type_label in ("PNG", "JPG", "JPEG", "GIF", "BMP", "WEBP"),
                **acl_metadata,
            }
        )
        points_batch.append(point)

        if len(points_batch) >= 32:
            client.upsert(collection_name=COLLECTION_NAME, points=points_batch)
            points_batch = []

    if points_batch:
        t3 = time.time()
        client.upsert(collection_name=COLLECTION_NAME, points=points_batch)
        print(f"[vectorize_file] [{filename}] upsert done, took={time.time()-t3:.1f}s", flush=True)

    t_total = time.time() - t0
    result = {
        "filename": filename,
        "status": "ok",
        "chunks": len(chunks),
        "deleted_old": deleted,
        "chars": len(text),
    }
    print(f"[vectorize_file] [{filename}] ALL DONE chunks={len(chunks)} total_time={t_total:.1f}s", flush=True)
    logger.info(f"[Vectorizer] 完成: {filename} → {len(chunks)} chunks入库")
    return result


# ── 5. CLI ────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if len(sys.argv) < 2:
        print("用法: python vectorizer.py <文件名>")
        sys.exit(1)
    result = vectorize_file(sys.argv[1])
    print(result)
