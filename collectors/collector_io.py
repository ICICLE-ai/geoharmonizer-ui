"""Write completed collector outputs to their final paths atomically."""

import json
import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile


class CollectionError(Exception):
    """An actionable error that contains no API secrets or signed URLs."""


@contextmanager
def atomic_file(path, mode):
    with NamedTemporaryFile(mode=mode, dir=path.parent, delete=False, prefix=".collect-") as handle:
        temporary = Path(handle.name)
        try:
            yield handle
            handle.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def write_manifest(path, content):
    with atomic_file(path, "w") as handle:
        json.dump(content, handle, indent=2)
        handle.write("\n")
