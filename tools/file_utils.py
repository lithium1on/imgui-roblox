"""Write generated build files without replacing an existing file until the write completes."""

from pathlib import Path
from tempfile import NamedTemporaryFile


def write_atomic(path: Path, data: bytes) -> None:
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    pending = Path(stream.name)
    try:
        with stream:
            stream.write(data)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)
