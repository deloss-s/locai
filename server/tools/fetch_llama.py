"""Puts the pinned llama-server into vendor/llama.cpp. Runs in `npm run setup`."""

import hashlib
import io
import json
import shutil
import sys
import tarfile
import urllib.request
from pathlib import Path, PurePosixPath

SHA256 = {"b13368": "615d610946ca893197d29d6fe4fced29db4a65aafc06c6883617902cdf8b066c"}

root = Path(__file__).parent.parent
version = json.loads((root / "locai_server/data/engine_support.json").read_text())["versions"]["llama.cpp"]
target = root / "vendor/llama.cpp"
mark = target / "VERSION"
if mark.exists() and mark.read_text() == version:
    sys.exit(0)
if version not in SHA256:
    sys.exit(f"Add the SHA-256 of {version} to {__file__}")

url = f"https://github.com/ggml-org/llama.cpp/releases/download/{version}/llama-{version}-bin-macos-arm64.tar.gz"
print(f"Downloading llama.cpp {version}")
data = urllib.request.urlopen(url, timeout=60).read()
if hashlib.sha256(data).hexdigest() != SHA256[version]:
    sys.exit("The llama.cpp archive has a wrong checksum")
shutil.rmtree(target, ignore_errors=True)
target.mkdir(parents=True)
with tarfile.open(fileobj=io.BytesIO(data)) as archive:
    for member in archive:
        name = PurePosixPath(member.name).name
        if name in ("llama-server", "LICENSE") or name.endswith(".dylib"):
            member.name = name
            archive.extract(member, target, filter="data")
mark.write_text(version)
