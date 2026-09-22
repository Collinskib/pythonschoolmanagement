import os
import sys
import subprocess
import zipfile

# Directories to prune entirely (matched by name, at any depth)
IGNORED_DIRS = {
    'venv', '.venv', '.git', '__pycache__', 'media', 'tmp',
    'staticfiles',      # collectstatic output — usually the biggest offender
    'node_modules',
    '.pytest_cache',
    'logs',
    'backups',
    '.mypy_cache',
    'htmlcov',
    '.devin',
}

# Exact filenames to skip
IGNORED_FILES = {
    'mwalimu_ease.zip', '.env', 'repomix-output.xml',
    'KSW_credentials.png',
}

# Extensions to skip (note: leading dot)
IGNORED_EXTENSIONS = ('.sqlite3', '.sqlite3-journal', '.log', '.zip')


def generate_requirements():
    """Runs pip freeze specifically using the project's venv pip."""
    print("📋 Generating requirements.txt via project venv...")

    venv_folder = 'venv'
    if not os.path.exists(os.path.join('.', venv_folder)) and os.path.exists(os.path.join('.', '.venv')):
        venv_folder = '.venv'

    if sys.platform == "win32":
        venv_pip_path = os.path.join('.', venv_folder, 'Scripts', 'pip.exe')
    else:
        venv_pip_path = os.path.join('.', venv_folder, 'bin', 'pip')

    if os.path.exists(venv_pip_path):
        try:
            result = subprocess.run([venv_pip_path, 'freeze'], capture_output=True, text=True, check=True)
            with open('requirements.txt', 'w') as f:
                f.write(result.stdout)
            print(f"✅ requirements.txt successfully created from {venv_folder}!")
        except Exception as e:
            print(f"❌ Error running venv pip freeze: {e}")
    else:
        print(f"⚠️ Could not find a venv at {venv_pip_path}.")
        print("Falling back to standard pip freeze...")
        try:
            result = subprocess.run(['pip', 'freeze'], capture_output=True, text=True, check=True)
            with open('requirements.txt', 'w') as f:
                f.write(result.stdout)
            print("✅ requirements.txt created using fallback pip.")
        except Exception as e:
            print(f"Error: {e}")


def audit_sizes(source_dir='.'):
    """Walks the tree (respecting the same exclusions the zip step will use)
    and prints the top space consumers, so you can see what's inflating
    the archive BEFORE you zip it."""
    sizes = {}
    for root, dirs, files in os.walk(source_dir):
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
        for file in files:
            if file in IGNORED_FILES or file.endswith(IGNORED_EXTENSIONS):
                continue
            path = os.path.join(root, file)
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            # bucket by top-level folder relative to source_dir
            rel = os.path.relpath(path, source_dir)
            top = rel.split(os.sep)[0]
            sizes[top] = sizes.get(top, 0) + size

    print("\n📊 Size breakdown (top-level, after exclusions):")
    for name, size in sorted(sizes.items(), key=lambda x: -x[1])[:15]:
        print(f"  {name:<30} {size / 1024 / 1024:8.2f} MB")
    total = sum(sizes.values())
    print(f"  {'TOTAL':<30} {total / 1024 / 1024:8.2f} MB\n")


def create_production_zip():
    generate_requirements()

    zip_filename = "mwalimu_ease.zip"

    print("\n🔍 Auditing what will go into the archive...")
    audit_sizes('.')

    print("⚡ Starting compression for Mwalimu Ease...")

    with zipfile.ZipFile(zip_filename, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for root, dirs, files in os.walk('.'):
            dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]

            for file in files:
                if file in IGNORED_FILES or file.endswith(IGNORED_EXTENSIONS):
                    continue
                if file == zip_filename:
                    continue

                file_path = os.path.join(root, file)
                archive_name = os.path.relpath(file_path, '.')
                zipf.write(file_path, archive_name)
                print(f"  [+] Added: {archive_name}")

    print("\n" + "=" * 50)
    print(f"🎉 Success! Your deployment archive is ready.")
    print(f"📂 Saved as: {os.path.abspath(zip_filename)}")
    print(f"📦 Size: {os.path.getsize(zip_filename) / 1024 / 1024:.2f} MB")
    print("=" * 50)


if __name__ == "__main__":
    create_production_zip()
