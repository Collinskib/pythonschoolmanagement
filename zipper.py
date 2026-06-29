import os
import sys
import subprocess
import zipfile

def generate_requirements():
    """Runs pip freeze specifically using the project's venv pip."""
    print("📋 Generating requirements.txt via project venv...")
    
    # Auto-detect if the local venv is named 'venv' or '.venv'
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
        except Exception as f_edge:
            print(f"Error: {f_edge}")

def create_production_zip():
    generate_requirements()
    
    zip_filename = "mwalimu_ease.zip"
    
    # Kept 'screenshot' out of here so your landing page images remain intact.
    # Excluded 'media' (user uploads) and 'tmp' (temp system files).
    ignored_patterns = {
        'venv', '.venv', '.git', '__pycache__', 'mwalimu_ease.zip', 
        '.env', 'repomix-output.xml', 'media', 'tmp'
    }
    
    print("\n⚡ Starting compression for Mwalimu Ease...")
    
    with zipfile.ZipFile(zip_filename, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for root, dirs, files in os.walk('.'):
            # Prune directories matching ignored patterns
            dirs[:] = [d for d in dirs if d not in ignored_patterns] 
            
            for file in files:
                # Bypass database files or custom exclusions
                if file.endswith('.sqlite3') or file in ignored_patterns:
                    continue
                
                file_path = os.path.join(root, file)
                archive_name = os.path.relpath(file_path, '.')
                zipf.write(file_path, archive_name)
                print(f"  [+] Added: {archive_name}")

    print("\n" + "="*50)
    print(f"🎉 Success! Your deployment archive is ready.")
    print(f"📂 Saved as: {os.path.abspath(zip_filename)}")
    print("="*50)

if __name__ == "__main__":
    create_production_zip()