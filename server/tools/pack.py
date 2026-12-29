"""Puts Python, the engines and the server into server/bundle, ready to go inside locai.app.

Runs in `npm run app:build`. Needs `npm run setup` first: Python and llama.cpp are taken from there.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
OUT = ROOT / "bundle"
PYTHON = OUT / "python"
# mflux needs torch only for original weights, and the app takes only ready mflux copies.
# Without it nothing can unpickle a file either. The rest of the list is used by torch alone.
LEFT_OUT = ["torch", "sympy", "mpmath", "networkx", "setuptools"]
# Parts of Python for windows, tests and installing packages.
NOT_NEEDED = shutil.ignore_patterns(
    "__pycache__", "test", "tests", "idlelib", "turtledemo", "tkinter", "ensurepip", "lib2to3", "site-packages",
    "config-3.*", "_tkinter*", "_test*", "*.a", "tcl[0-9]*", "tk[0-9]*", "itcl*", "thread[0-9]*", "libtcl*", "libtk*", "pkgconfig", "*.in",
    "EXTERNALLY-MANAGED",
)  # fmt: skip


def run(*command: str | Path, **options) -> str:
    return subprocess.run([str(c) for c in command], check=True, text=True, cwd=ROOT, **options).stdout


def copy_python() -> Path:
    source = Path(sys.base_prefix)
    name = f"python{sys.version_info.major}.{sys.version_info.minor}"
    shutil.copytree(source / "lib", PYTHON / "lib", ignore=NOT_NEEDED, symlinks=True)
    (PYTHON / "bin").mkdir()
    binary = Path(shutil.copy2(source / "bin" / name, PYTHON / "bin/python3"))
    (PYTHON / "lib" / name / "site-packages").mkdir()
    return binary


def install_packages(python: Path) -> None:
    skip = [part for name in LEFT_OUT for part in ("--no-emit-package", name)]
    options = ("--extra", "engines", "--no-dev", "--no-emit-project", "--frozen", "--quiet")
    exported = run("uv", "export", *options, *skip, stdout=subprocess.PIPE)
    listed = OUT / "packages.txt"
    listed.write_text(exported)
    run("uv", "pip", "install", "--quiet", "--python", python, "--no-deps", "--link-mode", "copy", "-r", listed)
    listed.unlink()
    # Scripts of the packages point to the build folder, and nobody calls them.
    for script in (PYTHON / "bin").iterdir():
        if script != python:
            script.unlink()


def copy_llama() -> None:
    """Only llama-server and the libraries it links to. Links between names become plain files."""
    source, target = ROOT / "vendor/llama.cpp", OUT / "vendor/llama.cpp"
    if not (source / "llama-server").exists():
        sys.exit("llama.cpp is missing. Run: npm run setup")
    target.mkdir(parents=True)
    waiting = ["llama-server"]
    while waiting:
        name = waiting.pop()
        if (target / name).exists():
            continue
        shutil.copy2(source / name, target / name)
        linked = run("otool", "-L", source / name, stdout=subprocess.PIPE).splitlines()[1:]
        waiting += [p for line in linked if (p := line.split()[0].removeprefix("@rpath/")) and (source / p).exists()]
    shutil.copy2(source / "LICENSE", target)


def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir()
    python = copy_python()
    install_packages(python)
    copy_llama()
    shutil.copytree(ROOT / "locai_server", OUT / "locai_server", ignore=shutil.ignore_patterns("__pycache__"))
    # The app must not write into itself, so the compiled files are made now and trusted without a date check.
    compiled = ("-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash")
    run(python, *compiled, "-s", OUT, PYTHON / "lib", OUT / "locai_server")
    check = "import locai_server.app, mlx_lm, mflux.callbacks.callback_manager as m; print('ok')"
    clean = {"PATH": "/usr/bin:/bin", "HOME": os.environ["HOME"], "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run([python, "-c", check], check=True, cwd=OUT, env=clean, stdout=subprocess.DEVNULL)
    size = sum(p.lstat().st_size for p in OUT.rglob("*") if p.is_file())
    print(f"Packed the server: {size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
