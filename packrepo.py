import os
from pathlib import Path

# --- CONFIGURATION ---
# Add any folders or files here that you want to skip
IGNORE_LIST = {
    'venv', '.git', '__pycache__', 'staticfiles', 'static', 
    'media', 'vscode-data', 'node_modules', '.pytest_cache',
    'db.sqlite3', 'repomix-output.xml', 'pack_code.py','.venv',
    'KSW_credentials.png'
}

# Only include these extensions to keep the file focused on logic
ALLOWED_EXTENSIONS = {'.py', '.html', '.css', '.js', '.sh', '.json', '.md'}

OUTPUT_FILE = "repomix-output.xml"

def should_ignore(path):
    """Check if the path or any of its parents are in the ignore list."""
    parts = Path(path).parts
    return any(part in IGNORE_LIST for part in parts)

def pack_repository():
    root_dir = Path(".")
    
    with open(OUTPUT_FILE, "w", encoding="utf-8") as out:
        out.write(f"Repository Structure and Content\n{'='*30}\n\n")
        
        # 1. Generate Directory Structure for context
        out.write("### DIRECTORY STRUCTURE ###\n")
        for path in sorted(root_dir.rglob("*")):
            if should_ignore(path):
                continue
            depth = len(path.parts) - 1
            indent = "  " * depth
            out.write(f"{indent}- {path.name}/\n" if path.is_dir() else f"{indent}- {path.name}\n")
        
        out.write("\n### FILE CONTENTS ###\n")
        
        # 2. Pack File Contents
        for path in sorted(root_dir.rglob("*")):
            if path.is_file() and not should_ignore(path):
                if path.suffix in ALLOWED_EXTENSIONS:
                    try:
                        content = path.read_text(encoding="utf-8")
                        out.write(f"\n<file path=\"{path}\">\n")
                        out.write(content)
                        out.write(f"\n</file>\n")
                        print(f"Packed: {path}")
                    except Exception as e:
                        print(f"Skipped {path}: {e}")

    print(f"\nDone! Context saved to {OUTPUT_FILE}")

if __name__ == "__main__":
    pack_repository()