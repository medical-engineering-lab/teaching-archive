"""转换引擎：LibreOffice headless、图片/文本转 PDF 与 PDF 校验。

本模块只做本地 I/O 与子进程调用，**不访问数据库**：

- Office：参数数组调用 `soffice`（绝不拼接 shell 字符串），每次使用独立
  `UserInstallation` 临时 profile，`HOME`/缓存指向临时目录，硬超时与退出码记录。
- 图片：Pillow 转单页 PDF，GIF 取首帧，按最大像素与最长边缩放。
- 文本：Pillow 渲染为 PDF（字体探测失败时退化，属已知限制，见 `roadmap.md` Q19）。
- 校验：文件头 + 解析器页数 + 大小区间；解析器缺失时退化为文件头与结构关键字探测。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from app.core.config import get_settings
from app.core.errors import ErrorCode
from app.core.logging import get_logger

logger = get_logger(__name__)

OFFICE_EXTENSIONS = frozenset({".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx"})
IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".gif"})
TEXT_EXTENSIONS = frozenset({".txt"})

_FONT_CANDIDATES = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


class ConversionError(Exception):
    """转换失败：携带稳定错误码与可对外展示的摘要（不含服务器路径）。"""

    def __init__(self, code: ErrorCode, summary: str) -> None:
        super().__init__(summary)
        self.code = code
        self.summary = summary


@dataclass(frozen=True)
class RunnerResult:
    """子进程执行结果的抽象，便于测试注入。"""

    returncode: int
    stdout: str = ""
    stderr: str = ""


Runner = Callable[[Sequence[str], int, dict[str, str]], RunnerResult]


@dataclass(frozen=True)
class ImageMeta:
    width: int
    height: int
    frames: int


# --------------------------------------------------------------------------- #
# 能力探测
# --------------------------------------------------------------------------- #
def find_soffice(binary: str | None = None) -> str | None:
    """定位 LibreOffice 可执行文件；找不到返回 None（调用方给出稳定错误码）。"""
    candidate = binary or get_settings().LIBREOFFICE_BIN
    found = shutil.which(candidate)
    if found:
        return found
    for path in (
        "C:/Program Files/LibreOffice/program/soffice.exe",
        "C:/Program Files (x86)/LibreOffice/program/soffice.exe",
        "/usr/bin/libreoffice",
        "/usr/bin/soffice",
    ):
        if Path(path).exists():
            return path
    return None


def find_font() -> str | None:
    for path in _FONT_CANDIDATES:
        if Path(path).exists():
            return path
    return None


# --------------------------------------------------------------------------- #
# 子进程
# --------------------------------------------------------------------------- #
def _clean_path() -> str:
    """给 soffice 用的 PATH：**剔掉 `/mnt/*`（Windows 盘挂载）**，Phase 249。

    ```text
    实测（2026-12-02 本机 WSL，PATH 里因此有 80 多个 /mnt/c、/mnt/e 目录）
      javaldx（LibreOffice 启动脚本里的 Java 探测）  默认 PATH → 59.6 秒
                                                     干净 PATH → 23 毫秒
      一次 docx→pdf 的总耗时                          60 秒 → 1 秒量级
    ```

    也就是说：用户点「预览」看到的 `timeout of 20000ms exceeded`，20 秒里
    后端其实一行转换都没做 —— 全花在 javaldx 顺着 Windows PATH 去 /mnt/c 找 JVM
    （9p 文件系统 stat 极慢）。Windows 侧的 `/mnt/c/.../javapath` 还会让它误判。

    保留其余条目（`/usr/local/bin` 之类本地工具链照旧），只去掉 Windows 挂载点。
    """
    raw = os.environ.get("PATH", "")
    kept = [item for item in raw.split(os.pathsep) if item and not item.startswith("/mnt/")]
    return os.pathsep.join(kept) or "/usr/local/bin:/usr/bin:/bin"


def _default_runner(cmd: Sequence[str], timeout: int, env: dict[str, str]) -> RunnerResult:
    try:
        completed = subprocess.run(  # noqa: S603 - 参数数组调用，无 shell
            list(cmd),
            timeout=timeout,
            check=False,
            capture_output=True,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise ConversionError(
            ErrorCode.FILE_CONVERSION_FAILED, "转换超时，请重试或改用更小的文件"
        ) from exc
    except OSError as exc:
        raise ConversionError(
            ErrorCode.FILE_CONVERSION_FAILED, "转换进程无法启动"
        ) from exc
    return RunnerResult(
        returncode=completed.returncode,
        stdout=(completed.stdout or b"").decode("utf-8", "replace")[:2000],
        stderr=(completed.stderr or b"").decode("utf-8", "replace")[:2000],
    )


# --------------------------------------------------------------------------- #
# Office -> PDF
# --------------------------------------------------------------------------- #
def convert_office(
    source: Path,
    target: Path,
    *,
    timeout: int,
    binary: str | None = None,
    runner: Runner | None = None,
) -> Path:
    """调用 LibreOffice headless 转换；失败抛 `ConversionError`，不修改源文件。"""
    executable = find_soffice(binary)
    if executable is None:
        raise ConversionError(
            ErrorCode.FILE_CONVERSION_FAILED, "转换服务不可用（未安装 LibreOffice）"
        )
    ext = source.suffix.lower()
    if ext not in OFFICE_EXTENSIONS:
        raise ConversionError(ErrorCode.FILE_CONVERSION_FAILED, "不支持该类型的 Office 转换")

    with tempfile.TemporaryDirectory(prefix="tams-lo-") as tmp:
        workdir = Path(tmp)
        profile = workdir / "profile"
        outdir = workdir / "out"
        profile.mkdir(parents=True, exist_ok=True)
        outdir.mkdir(parents=True, exist_ok=True)
        # 源文件名只允许 UUID + 规范扩展名，避免参数注入与路径穿越
        safe_source = workdir / f"source{ext}"
        shutil.copyfile(source, safe_source)

        env = {
            "HOME": str(workdir),
            "TMPDIR": str(workdir),
            # Phase 249：**必须传干净的 PATH**，见 `_clean_path()` 的实测数据
            "PATH": _clean_path(),
        }
        cmd = [
            executable,
            "--headless",
            "--norestore",
            "--nolockcheck",
            "--nodefault",
            "--nofirststartwizard",
            "--nologo",
            f"-env:UserInstallation={profile.as_uri()}",
            "--convert-to",
            "pdf",
            "--outdir",
            str(outdir),
            str(safe_source),
        ]
        execute = runner or _default_runner
        result = execute(cmd, timeout, env)
        if result.returncode != 0:
            logger.warning(
                "office_conversion_failed",
                extra={"returncode": result.returncode, "summary": result.stderr[:200]},
            )
            raise ConversionError(
                ErrorCode.FILE_CONVERSION_FAILED,
                f"转换进程返回非零退出码 {result.returncode}",
            )

        produced = outdir / f"{safe_source.stem}.pdf"
        if not produced.is_file():
            raise ConversionError(ErrorCode.FILE_CONVERSION_FAILED, "转换未产生 PDF 输出")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(produced, target)
    return target


# --------------------------------------------------------------------------- #
# 图片 / 文本 -> PDF
# --------------------------------------------------------------------------- #
def convert_image(source: Path, target: Path, *, max_pixels: int, max_edge: int) -> ImageMeta:
    """图片转单页 PDF：GIF 取首帧，超大图按最长边缩放，防止解压炸弹。"""
    from PIL import Image, ImageSequence

    try:
        with Image.open(source) as image:
            frames = int(getattr(image, "n_frames", 1))
            width, height = image.size
            if width * height > max_pixels:
                raise ConversionError(ErrorCode.FILE_TOO_LARGE, "图片像素数超过限制")
            first = next(ImageSequence.Iterator(image))
            page = first.convert("RGB")
    except ConversionError:
        raise
    except Exception as exc:  # noqa: BLE001 - Pillow 解码异常形态较多
        raise ConversionError(ErrorCode.FILE_CONVERSION_FAILED, "图片解码失败") from exc

    longest = max(page.size)
    if longest > max_edge:
        ratio = max_edge / float(longest)
        page = page.resize(
            (max(1, int(page.width * ratio)), max(1, int(page.height * ratio)))
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        page.save(target, "PDF", resolution=150.0)
    except Exception as exc:  # noqa: BLE001
        raise ConversionError(ErrorCode.FILE_CONVERSION_FAILED, "图片转 PDF 失败") from exc
    return ImageMeta(width=width, height=height, frames=frames)


def convert_text(
    source: Path, target: Path, *, font_path: str | None = None, lines_per_page: int = 45
) -> None:
    """文本转 PDF：按行分页渲染；字体缺失时使用默认字体（中文可能不可读）。"""
    from PIL import Image, ImageDraw, ImageFont

    try:
        raw = source.read_bytes()
    except OSError as exc:
        raise ConversionError(ErrorCode.FILE_CONVERSION_FAILED, "文本读取失败") from exc
    text = raw.decode("utf-8", "replace")
    lines = text.splitlines() or [""]

    resolved_font = font_path or find_font()
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont
    if resolved_font:
        try:
            font = ImageFont.truetype(resolved_font, 14)
        except OSError:
            font = ImageFont.load_default()
    else:
        font = ImageFont.load_default()

    width, height = 1240, 1754  # A4 @150dpi
    margin, line_height = 60, 22
    pages: list[Image.Image] = []
    for start in range(0, len(lines), lines_per_page):
        page = Image.new("RGB", (width, height), "white")
        draw = ImageDraw.Draw(page)
        for offset, line in enumerate(lines[start : start + lines_per_page]):
            draw.text(
                (margin, margin + offset * line_height), line[:200], fill="black", font=font
            )
        pages.append(page)

    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        first, *rest = pages
        first.save(target, "PDF", resolution=150.0, save_all=True, append_images=rest)
    except Exception as exc:  # noqa: BLE001
        raise ConversionError(ErrorCode.FILE_CONVERSION_FAILED, "文本转 PDF 失败") from exc


# --------------------------------------------------------------------------- #
# PDF 校验
# --------------------------------------------------------------------------- #
def count_pages(path: Path) -> tuple[int | None, str | None]:
    """返回 (页数, 降级原因)。解析器不可用时页数为 None 并给出降级原因。"""
    try:
        import fitz  # PyMuPDF；缺失时降级
    except ImportError:
        return _count_pages_degraded(path), "pymupdf_unavailable"
    try:
        with fitz.open(path) as document:
            return int(document.page_count), None
    except Exception as exc:  # noqa: BLE001 - 解析器异常形态较多
        raise ConversionError(ErrorCode.FILE_CONVERSION_FAILED, "PDF 无法解析") from exc


def _count_pages_degraded(path: Path) -> int | None:
    """无解析器时的保守探测：统计 `/Type /Page` 标记。"""
    try:
        payload = path.read_bytes()
    except OSError:
        return None
    return max(payload.count(b"/Type /Page"), payload.count(b"/Type/Page")) or None


def validate_pdf(
    path: Path, *, min_size: int | None = None, max_size: int | None = None
) -> int | None:
    """校验生成的 PDF 合法性，返回页数（解析器缺失时为 None）。"""
    settings = get_settings()
    lower = settings.CONVERSION_PDF_MIN_SIZE if min_size is None else min_size
    upper = settings.CONVERSION_PDF_MAX_SIZE if max_size is None else max_size

    if not path.is_file():
        raise ConversionError(ErrorCode.FILE_CONVERSION_FAILED, "转换输出不存在")
    size = path.stat().st_size
    if size < lower:
        raise ConversionError(ErrorCode.FILE_CONVERSION_FAILED, "转换输出过小，可能已损坏")
    if size > upper:
        raise ConversionError(ErrorCode.FILE_TOO_LARGE, "转换输出超过大小上限")
    with path.open("rb") as handle:
        if not handle.read(5).startswith(b"%PDF-"):
            raise ConversionError(ErrorCode.FILE_CONVERSION_FAILED, "转换输出不是合法 PDF")

    pages, degraded = count_pages(path)
    if pages is not None and pages < 1:
        raise ConversionError(ErrorCode.FILE_CONVERSION_FAILED, "转换输出没有有效页面")
    if degraded:
        logger.info("pdf_page_count_degraded", extra={"reason": degraded})
    return pages


def supports_conversion(extension: str) -> bool:
    ext = extension.lower()
    return ext in OFFICE_EXTENSIONS | IMAGE_EXTENSIONS | TEXT_EXTENSIONS
