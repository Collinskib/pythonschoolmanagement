import hashlib
import json
import os
import sys
import subprocess
import zipfile

# Directories to prune entirely (matched by name, at any depth)
IGNORED_DIRS = {
    'venv', '.venv', '.git', '__pycache__', 'media', 'tmp',
    'staticfiles',      # collectstatic output — usually the biggest offender
    'node_modules',
    'mobile',           # Expo app dev project — not deployed to the Django server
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
    'KSW_credentials.png', '.zipper_state.json',
    'requirements-local.txt',   # full local freeze — dev machines only
}

# Top-level packages the cPanel app actually imports/needs. zipper.py traces
# their `Requires:` metadata and pins the whole dependency closure into
# requirements.txt, so local-only tooling (playwright, selenium,
# kittentts/onnxruntime, numpy, soundfile, ...) never reaches the server.
# Add a package here when production code gains a new third-party import.
# NOTE: ortools (timetable solver) is intentionally absent — it's not
# installed locally either; add it to deploy the generator.
PROD_PACKAGES = {
    'django', 'django-allauth', 'django-environ', 'django-passkeys',
    'pymysql', 'pyjwt', 'pillow', 'pillow-heif', 'reportlab', 'qrcode',
    'python-docx', 'openpyxl', 'xlrd', 'pypdf', 'requests', 'whitenoise',
    'python-dotenv',
}

# Large deployable artifacts: only zipped when their content changed since the
# last zip that included them. The marker lives in STATE_FILE (never zipped).
TRACKED_ARTIFACTS = ('static/downloads/mwalimu-ease.apk',)
STATE_FILE = '.zipper_state.json'

# Extensions to skip (note: leading dot)
IGNORED_EXTENSIONS = ('.sqlite3', '.sqlite3-journal', '.log', '.zip')


def _norm_name(name):
    """PEP 503-style normalization so 'pillow_heif' == 'pillow-heif'."""
    return name.strip().lower().replace('_', '-').replace('.', '-')


def _pip_freeze_lines(pip_path):
    result = subprocess.run([pip_path, 'freeze'], capture_output=True, text=True, check=True)
    # {normalized_name: original_pinned_line}
    lines = {}
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        name = line.split('==', 1)[0].split('@', 1)[0]
        lines[_norm_name(name)] = line
    return lines


def _prod_dep_closure(pip_path):
    """BFS over `pip show` Requires: fields starting from PROD_PACKAGES.

    Returns the set of normalized names that make up the production
    dependency closure (roots + everything they transitively require).
    """
    wanted = {_norm_name(p) for p in PROD_PACKAGES}
    seen, queue = set(), list(wanted)
    while queue:
        name = queue.pop()
        if name in seen:
            continue
        seen.add(name)
        try:
            out = subprocess.run([pip_path, 'show', name],
                                 capture_output=True, text=True, check=True).stdout
        except Exception:
            note = " (listed in PROD_PACKAGES)" if name in wanted else ""
            print(f"  ⚠️ {name} not installed in the venv{note} — skipping.")
            continue
        for line in out.splitlines():
            if line.startswith('Requires:'):
                for dep in line.split(':', 1)[1].split(','):
                    dep = _norm_name(dep)
                    if dep and dep not in seen:
                        queue.append(dep)
    return seen


def generate_requirements():
    """Freeze the venv, then write a production-only requirements.txt.

    The full local freeze goes to requirements-local.txt (kept out of the
    zip) so dev-machine tooling is still recorded. requirements.txt gets
    only the pinned dependency closure of PROD_PACKAGES — that's what
    cPanel installs.
    """
    print("📋 Generating requirements.txt (production-only) via project venv...")

    venv_folder = 'venv'
    if not os.path.exists(os.path.join('.', venv_folder)) and os.path.exists(os.path.join('.', '.venv')):
        venv_folder = '.venv'

    if sys.platform == "win32":
        venv_pip_path = os.path.join('.', venv_folder, 'Scripts', 'pip.exe')
    else:
        venv_pip_path = os.path.join('.', venv_folder, 'bin', 'pip')

    if not os.path.exists(venv_pip_path):
        print(f"⚠️ Could not find a venv at {venv_pip_path}.")
        print("Falling back to standard pip freeze...")
        venv_pip_path = 'pip'

    try:
        frozen = _pip_freeze_lines(venv_pip_path)
    except Exception as e:
        print(f"❌ Error running pip freeze: {e}")
        return

    # Full local environment, for dev reference / recreating the venv.
    with open('requirements-local.txt', 'w') as f:
        f.write('\n'.join(sorted(frozen.values(), key=str.lower)) + '\n')

    prod_names = _prod_dep_closure(venv_pip_path)
    missing = sorted(prod_names - set(frozen))
    for name in missing:
        print(f"  ⚠️ {name} required by a prod package but missing from pip freeze — not pinned.")

    prod_lines = sorted((frozen[n] for n in prod_names if n in frozen), key=str.lower)
    with open('requirements.txt', 'w') as f:
        f.write('\n'.join(prod_lines) + '\n')

    dropped = sorted(set(frozen) - prod_names)
    print(f"✅ requirements.txt: {len(prod_lines)} production packages "
          f"(dropped {len(dropped)} local-only: {', '.join(dropped) or 'none'})")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def _save_state(state):
    with open(STATE_FILE, 'w') as f:
        json.dump(state, f, indent=2)


def plan_artifacts(force=False):
    """Decide which tracked artifacts go in the archive.

    Returns (include_map, skipped) — include_map maps relpath -> sha256 for
    files that should be zipped; skipped lists relpaths left out because they
    are unchanged. State is NOT updated here — the caller saves it after the
    zip succeeds.
    """
    state = _load_state()
    include, skipped = {}, []
    for path in TRACKED_ARTIFACTS:
        if not os.path.exists(path):
            continue
        digest = _sha256(path)
        if not force and state.get('artifacts', {}).get(path) == digest:
            skipped.append(path)
        else:
            include[path] = digest
    return include, skipped


def audit_sizes(source_dir='.', skip=()):
    """Walks the tree (respecting the same exclusions the zip step will use)
    and prints the top space consumers, so you can see what's inflating
    the archive BEFORE you zip it."""
    sizes = {}
    for root, dirs, files in os.walk(source_dir):
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
        for file in files:
            path = os.path.join(root, file)
            if file in IGNORED_FILES or file.endswith(IGNORED_EXTENSIONS) or os.path.relpath(path, source_dir) in skip:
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
    force = '--force-artifacts' in sys.argv

    generate_requirements()

    zip_filename = "mwalimu_ease.zip"

    include, skipped = plan_artifacts(force=force)
    for path in skipped:
        print(f"  [~] Skipping {path} — unchanged since last upload (use --force-artifacts to include anyway)")

    print("\n🔍 Auditing what will go into the archive...")
    audit_sizes('.', skip=skipped)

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
                if archive_name in skipped:
                    continue
                zipf.write(file_path, archive_name)
                print(f"  [+] Added: {archive_name}")

    # Record the hashes of what this zip carries so next run can skip them.
    state = _load_state()
    artifacts = state.setdefault('artifacts', {})
    artifacts.update(include)
    _save_state(state)

    print("\n" + "=" * 50)
    print(f"🎉 Success! Your deployment archive is ready.")
    print(f"📂 Saved as: {os.path.abspath(zip_filename)}")
    print(f"📦 Size: {os.path.getsize(zip_filename) / 1024 / 1024:.2f} MB")
    print("=" * 50)


if __name__ == "__main__":
    create_production_zip()
