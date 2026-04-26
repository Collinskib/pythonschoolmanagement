import os
from pathlib import Path

def cleanup_legacy_modals():
    # Define paths relative to project root
    base_path = Path("portal/templates/portal/modals")
    
    files_to_remove = [
        "manage_grades_modal.html",
        "add_grade_modal.html",
        "add_stream_modal.html",
        "edit_grade_modal.html"
    ]
    
    print("🚀 Starting Modal Cleanup...")
    
    for filename in files_to_remove:
        file_path = base_path / filename
        try:
            if file_path.exists():
                os.remove(file_path)
                print(f"✅ Deleted: {file_path}")
            else:
                print(f"⚠️  Skipped: {file_path} (File not found)")
        except Exception as e:
            print(f"❌ Error deleting {filename}: {e}")

    print("\n⚠️  ACTION REQUIRED: Manually remove the corresponding paths from portal/urls.py")
    print("⚠️  ACTION REQUIRED: Remove the old view functions from portal/views.py")

if __name__ == "__main__":
    cleanup_legacy_modals()