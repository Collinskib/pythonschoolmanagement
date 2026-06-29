import os
import django

# 1. Setup Django environment
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'schoolmanagement.settings')
django.setup()

from portal.models import User, School
from allauth.socialaccount.models import SocialApp, SocialAccount
from django.contrib.sites.models import Site

def absolute_reset():
    print("🧹 Starting Bulletproof Reset...")

    # --- PHASE 1: Data Wipe ---
    # Delete schools (cascades to students/grades)
    School.objects.all().delete()
    print("🗑️ All schools and related data wiped.")

    # --- PHASE 2: User Account Repair ---
    # We find your account and strip the 'ADMIN' status and school link
    # This prevents the dashboard redirect loop.
    target_email = "your-email@gmail.com" # <--- UPDATE THIS
    
    users = User.objects.all()
    for u in users:
        if u.is_superuser:
            u.school = None
            u.role = 'ADMIN' # Keep superusers as admins
            u.save()
        else:
            # Reset your Google Test account specifically
            if u.email == target_email:
                u.school = None
                u.role = 'TEACHER' # Reset role so Setup View accepts you
                u.save()
                print(f"🔄 Reset test account: {u.email}")
            else:
                u.delete()

    # --- PHASE 3: Social Auth Restoration ---
    # Ensure Google Login doesn't return a "Plain HTML" or "Failure" page
    site, _ = Site.objects.get_or_create(pk=1, defaults={'domain': '127.0.0.1:8000', 'name': '127.0.0.1'})
    
    # Read credentials from environment variables — never hardcode them.
    CID = os.environ.get('GOOGLE_CLIENT_ID', '')
    SEC = os.environ.get('GOOGLE_SECRET', '')
    if not CID or not SEC:
        print("ERROR: GOOGLE_CLIENT_ID and GOOGLE_SECRET must be set in the environment.")
        return

    app, created = SocialApp.objects.get_or_create(
        provider='google',
        defaults={'name': 'Google', 'client_id': CID, 'secret': SEC}
    )
    if not created:
        app.client_id = CID
        app.secret = SEC
        app.save()
    app.sites.add(site)
    print("🔑 Google SocialApp restored and linked to Site ID 1.")

    print("\n" + "="*40)
    print("✅ RESET COMPLETE")
    print("1. Open INCOGNITO window.")
    print("2. Login with Google.")
    print("3. You should land on the SETUP SCHOOL page immediately.")
    print("="*40)

if __name__ == "__main__":
    absolute_reset()