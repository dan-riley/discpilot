from pathlib import Path
from os import walk
from zipfile import ZIP_DEFLATED, ZipFile


PROJECT_ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_PATH = PROJECT_ROOT / "dist" / "DiscPilot-windows-source.zip"
ARCHIVE_ROOT = "DiscPilot"
EXCLUDED_DIRECTORIES = {
    ".conda",
    ".eggs",
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".venv",
    ".vscode",
    "__pycache__",
    "build",
    "dist",
    "node_modules",
    "venv",
}
EXCLUDED_FILES = {".DS_Store", ".git", "Thumbs.db", ".coverage"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo"}


def main() -> None:
    ARCHIVE_PATH.parent.mkdir(parents=True, exist_ok=True)
    included_files = 0

    with ZipFile(ARCHIVE_PATH, "w", compression=ZIP_DEFLATED) as archive:
        for current_root, directories, filenames in walk(PROJECT_ROOT):
            directories[:] = sorted(
                name
                for name in directories
                if name not in EXCLUDED_DIRECTORIES and not name.endswith(".egg-info")
            )
            root = Path(current_root)

            for filename in sorted(filenames):
                path = root / filename
                relative_path = path.relative_to(PROJECT_ROOT)
                if (
                    filename in EXCLUDED_FILES
                    or filename in EXCLUDED_DIRECTORIES
                    or path.suffix in EXCLUDED_SUFFIXES
                    or path.is_symlink()
                ):
                    continue

                archive_path = Path(ARCHIVE_ROOT) / relative_path
                archive.write(path, archive_path.as_posix())
                included_files += 1

    size_mib = ARCHIVE_PATH.stat().st_size / (1024 * 1024)
    print(f"Created {ARCHIVE_PATH} ({included_files} files, {size_mib:.1f} MiB)")


if __name__ == "__main__":
    main()
