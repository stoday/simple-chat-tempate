"""File formats accepted as generated chat attachments."""

from contextlib import contextmanager
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory


GENERATED_FILE_TYPES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".csv": "text/csv",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".svg": "image/svg+xml",
    ".svgz": "image/svg+xml",
    ".pdf": "application/pdf",
    ".eps": "application/postscript",
    ".ps": "application/postscript",
    ".pgf": "application/octet-stream",
    ".raw": "application/octet-stream",
    ".rgba": "application/octet-stream",
    ".html": "text/html",
    ".htm": "text/html",
}


@contextmanager
def script_workspace(output_dir: Path):
    # Relative saves belong to this tool call. Never scan the project or
    # publish arbitrary temporary files written by plotting libraries.
    with TemporaryDirectory(prefix="heranchat-plot-") as folder:
        root = Path(folder).resolve()
        yield root
        for path in root.rglob("*"):
            if path.suffix.lower() not in GENERATED_FILE_TYPES or not path.is_file():
                continue
            target = output_dir / path.relative_to(root)
            if not path.resolve().is_relative_to(root) or not target.resolve().is_relative_to(output_dir):
                continue
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                copyfile(path, target)
