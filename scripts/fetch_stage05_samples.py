"""Download only the explicitly licensed, hashed fixtures in the Phase 5 manifest."""
from argparse import ArgumentParser
from hashlib import sha256, file_digest
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote, urlsplit
from urllib.request import urlopen

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "raw"
MAX_FILE = 160 * 1024**2


def main():
    parser = ArgumentParser()
    parser.add_argument("files", nargs="*", help="names from the CC0 manifest; defaults to all")
    selected = parser.parse_args().files
    manifest = json.loads((FIXTURES / "public-samples.json").read_text("utf-8"))
    if set(selected) - {row["file"] for row in manifest}:
        parser.error("some names are not in the approved sample manifest")
    for row in manifest:
        name = row["file"]
        if selected and name not in selected:
            continue
        if row["license"] != "CC0 1.0" or Path(name).name != name:
            raise ValueError("invalid sample manifest")
        target = FIXTURES / name
        if target.exists():
            with target.open("rb") as f:
                if file_digest(f, "sha256").hexdigest() != row["sha256"]:
                    raise ValueError(f"{name}: local file differs; will not overwrite it")
            print(f"OK {name}")
            continue
        url = urlsplit(row["url"])
        if url.scheme != "https" or url.hostname != "raw.pixls.us" or not url.path.startswith("/getfile.php/"):
            raise ValueError("unapproved sample download host")
        with urlopen(quote(row["url"], safe=":/()%"), timeout=80) as src:
            if urlsplit(src.geturl()).hostname != url.hostname:
                raise ValueError("unexpected sample download redirect")
            with NamedTemporaryFile(dir=FIXTURES, prefix=".download-", delete=False) as tmp:
                path = Path(tmp.name)
                try:
                    total, digest = 0, sha256()
                    while chunk := src.read(1024**2):
                        total += len(chunk)
                        if total > MAX_FILE:
                            raise ValueError("sample exceeds expected download size")
                        digest.update(chunk)
                        tmp.write(chunk)
                    if digest.hexdigest() != row["sha256"]:
                        raise ValueError(f"{name}: SHA-256 mismatch")
                    tmp.close()
                    # Windows rename refuses to replace a concurrently created target.
                    path.rename(target)
                finally:
                    tmp.close()
                    path.unlink(missing_ok=True)
        print(f"OK {name} ({total:,} bytes)")


if __name__ == "__main__":
    main()

