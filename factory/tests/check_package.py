"""Check the actual archives after the UI build and Playwright have left artifacts."""

import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory() as directory:
        out = Path(directory)
        subprocess.run(["uv", "build", "--out-dir", directory], cwd=ROOT, check=True)
        with tarfile.open(next(out.glob("*.tar.gz"))) as source:
            files = {member.name.split("/", 1)[1] for member in source if member.isfile()}
        with zipfile.ZipFile(next(out.glob("*.whl"))) as wheel:
            installed = {name for name in wheel.namelist() if ".dist-info/" not in name}

    generated = ("web/dist/", "web/test-results/", "web/playwright-report/", "web/node_modules/")
    unexpected = {name for name in files if name.startswith(generated)}
    assert not unexpected, f"Generated web files in source archive: {sorted(unexpected)[:5]}"
    assert {"web/package-lock.json", "web/src/main.tsx", "deploy/Dockerfile", "uv.lock"} <= files
    assert "web/public/assets/factory.svg" in files, "Missing Factory icon in source archive"
    runtime = {
        path.relative_to(ROOT / "src").as_posix()
        for path in (ROOT / "src" / "agensh_factory").rglob("*")
        if path.suffix in {".py", ".mako"} and path.is_file()
    }
    assert installed == runtime, f"Wheel differs from runtime: {sorted(installed ^ runtime)}"
    assert {"src/" + name for name in runtime} <= files
    print(f"Verified {len(files)} source entries and {len(installed)} runtime files")


if __name__ == "__main__":
    main()
