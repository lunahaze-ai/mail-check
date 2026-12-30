import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

import pytest

from tools import server_dependencies as deps


def test_includes_ocr_and_shared_workers():
    roots = deps.requirements()
    assert all(any(r.startswith(name) for r in roots) for name in ("rapidocr-onnxruntime", "pika"))


def test_transitive_and_version_checks(monkeypatch):
    class Package:
        version = "1.0"
        requires = ["child>=2", "absent; extra == 'optional'"]

    class Child:
        version = "1.0"
        requires = []

    monkeypatch.setattr(deps.metadata, "distribution", lambda name: {"parent": Package, "child": Child}[name])
    assert deps.missing(["parent"]) == ["child>=2"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows launcher integration")
def test_launchers_install_offline_and_preserve_running_server_on_error(tmp_path):
    root = tmp_path / "server folder"
    (root / "tools").mkdir(parents=True)
    for file in ("start.bat", "restart.bat", "tools/server_python.bat", "tools/server_dependencies.py"):
        shutil.copyfile(deps.ROOT / file, root / file)
    subprocess.run([sys.executable, "-m", "venv", str(root / ".venv")], check=True)
    (root / "mailcheck/web").mkdir(parents=True)
    for name in ("uvicorn.py", "mailcheck/__init__.py", "mailcheck/web/gateway.py"):
        (root / name).touch()
    (root / "mailcheck/screenshot_ai.py").write_text("from rapidocr_onnxruntime import RapidOCR as _reader")
    (root / "mailcheck/web/supervisor.py").write_text(
        "import sys; print('TEST SUPERVISOR', sys.argv[1]); "
        "sys.exit(3 if '--request-restart' in sys.argv else 0)")
    project = root / "pyproject.toml"
    project.write_text('[project]\ndependencies=["rapidocr-onnxruntime>=1"]\n[project.optional-dependencies]\nshared=["pika"]')
    wheels = root / "wheels"
    wheels.mkdir()
    for name in ("rapidocr_onnxruntime", "pika"):
        info = f"{name}-1.0.dist-info"
        with zipfile.ZipFile(wheels / f"{name}-1.0-py3-none-any.whl", "w") as wheel:
            wheel.writestr(name + ".py", "class RapidOCR: pass")
            wheel.writestr(info + "/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n")
            wheel.writestr(info + "/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
            wheel.writestr(info + "/RECORD", "")

    def launch(name):
        env = dict(os.environ, PIP_NO_INDEX="1", PIP_FIND_LINKS=wheels.as_uri(), PYTHONPATH="")
        env["PATH"] = str(root / ".venv/Scripts") + os.pathsep + env["PATH"]
        return subprocess.run(["cmd.exe", "/d", "/c", name], cwd=root, env=env, text=True,
                              input="x", stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)

    first = launch("restart.bat")
    assert first.returncode == 0, first.stdout
    assert first.stdout.count("Installing missing") == 1
    assert first.stdout.count("OCR ready") == 1
    assert "TEST SUPERVISOR --request-restart" in first.stdout
    assert "TEST SUPERVISOR --prompt-broker" in first.stdout
    second = launch("start.bat")
    assert second.returncode == 0 and "Installing missing" not in second.stdout, second.stdout
    project.write_text(project.read_text().replace(">=1", ">=2"))
    failed = launch("restart.bat")
    assert failed.returncode != 0 and "TEST SUPERVISOR" not in failed.stdout, failed.stdout
