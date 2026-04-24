import os
import shutil

def restore_backups():
    """Restores files from .bak if they exist to start fresh."""
    files_to_check = [
        "portal/urls.py",
        "portal/views.py",
        "templates/portal/dashboards/dashboard_teacher.html",
        "templates/portal/dashboards/dashboard_admin.html"
    ]
    for f in files_to_check:
        bak = f + ".bak"
        if os.path.exists(bak):
            shutil.copy2(bak, f)
            print(f"🔄 Restored {f} from backup.")

def apply_clean_update():
    # 1. Add the View (Appending safely)
    with open("portal/views.py", "a") as f:
        f.write("\n\n@login_required\ndef enter_marks_view(request):\n"
                "    return render(request, 'portal/marks_entry.html', {'students': Student.objects.all()})\n")

    # 2. Add the URL and the missing Import
    with open("portal/urls.py", "r") as f:
        lines = f.readlines()
    
    with open("portal/urls.py", "w") as f:
        f.write("from .views import enter_marks_view\n") # Ensure import is at top
        for line in lines:
            if "urlpatterns = [" in line:
                f.write(line + "    path('marks/manage/', enter_marks_view, name='enter_marks_manage'),\n")
            else:
                f.write(line)

    # 3. Clean Dashboard Update (Using a specific anchor)
    # We look for the 'Quick Actions' grid to place the button neatly
    dash_files = [
        "templates/portal/dashboards/dashboard_teacher.html",
        "templates/portal/dashboards/dashboard_admin.html"
    ]
    
    # Matching the styling of your existing dashboard buttons
    button_html = """
    <a href="{% url 'portal:enter_marks_manage' %}" class="flex flex-col items-center p-4 bg-white dark:bg-slate-800 rounded-xl shadow-sm border border-slate-100 dark:border-slate-700 hover:shadow-md transition-all">
        <div class="p-3 bg-indigo-50 dark:bg-indigo-900/30 rounded-lg text-indigo-600 dark:text-indigo-400 mb-3">
            <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="True"></path></svg>
        </div>
        <span class="text-sm font-semibold">Enter Marks</span>
    </a>"""

    for dash in dash_files:
        if os.path.exists(dash):
            with open(dash, "r") as f:
                content = f.read()
            
            # We insert it right at the start of the grid content
            if '<div class="grid grid-cols-2 md:grid-cols-4 gap-4">' in content:
                new_content = content.replace(
                    '<div class="grid grid-cols-2 md:grid-cols-4 gap-4">',
                    '<div class="grid grid-cols-2 md:grid-cols-4 gap-4">' + button_html
                )
                with open(dash, "w") as f:
                    f.write(new_content)
                print(f"✅ Neatly added button to {dash}")

if __name__ == "__main__":
    restore_backups()
    apply_clean_update()
    print("\n✨ Layout repaired! Refresh your browser.")