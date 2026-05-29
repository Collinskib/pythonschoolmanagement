import os
import subprocess
import zipfile

def generate_requirements():
    """Runs pip freeze specifically using the project's venv pip."""
    print("📋 Generating requirements.txt via project venv...")
    
    # Path to your local virtual environment's pip binary on Linux
    venv_pip_path = os.path.join('.', 'venv', 'bin', 'pip')
    
    if os.path.exists(venv_pip_path):
        try:
            # Run pip freeze using the virtual environment's pip directly
            result = subprocess.run([venv_pip_path, 'freeze'], capture_output=True, text=True, check=True)
            
            with open('requirements.txt', 'w') as f:
                f.write(result.stdout)
            print("✅ requirements.txt successfully created from venv!")
        except Exception as e:
            print(f"❌ Error running venv pip freeze: {e}")
    else:
        print(f"⚠️ Could not find a venv at {venv_pip_path}.")
        print("💡 Make sure your local virtual environment folder is named 'venv' and lives in this directory.")
        print("Falling back to standard pip freeze...")
        try:
            result = subprocess.run(['pip', 'freeze'], capture_output=True, text=True, check=True)
            with open('requirements.txt', 'w') as f:
                f.write(result.stdout)
        except Exception as f_edge:
            print(f"Error: {f_edge}")

def create_production_zip():
    # Freeze the venv dependencies first
    generate_requirements()
    
    zip_filename = "mwalimu_ease.zip"
    
    # ADDED: '.env' to ignored_patterns so your local secrets don't leak online
    ignored_patterns = {'venv', '.git', '__pycache__', 'mwalimu_ease.zip', '.env','repomix-output.xml'}
    
    print("\n⚡ Starting compression for Mwalimu Ease...")
    
    with zipfile.ZipFile(zip_filename, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for root, dirs, files in os.walk('.'):
            dirs[:] = [d for d in dirs if d not in ignored_patterns]
            for file in files:
                # Also checks here to ensure '.env' file names are explicitly bypassed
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
