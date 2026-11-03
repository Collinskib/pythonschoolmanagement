#!/usr/bin/env python3
"""
School Management System - Verification Script
Checks that all components are properly configured and working
"""

import os
import sys
from pathlib import Path

def check_files():
    """Verify all required files exist"""
    print("\n📁 Checking file structure...")
    
    required_files = {
        'Models': 'portal/models.py',
        'Views': 'portal/views.py',
        'URLs': 'portal/urls.py',
        'Admin': 'portal/admin.py',
        'Base Template': 'templates/portal/base.html',
        'Login Template': 'templates/portal/login.html',
        'Teacher Dashboard': 'templates/portal/dashboards/dashboard_teacher.html',
        'Student Dashboard': 'templates/portal/dashboards/dashboard_student.html',
        'Parent Dashboard': 'templates/portal/dashboards/dashboard_parent.html',
        'Admin Dashboard': 'templates/portal/dashboards/dashboard_admin.html',
        'Settings': 'schoolmanagement/settings.py',
        'Root URLs': 'schoolmanagement/urls.py',
        'Database': 'db.sqlite3',
    }
    
    all_exist = True
    for name, path in required_files.items():
        if os.path.exists(path):
            print(f"  ✅ {name:<20} - {path}")
        else:
            print(f"  ❌ {name:<20} - {path} (MISSING)")
            all_exist = False
    
    return all_exist

def check_django():
    """Verify Django configuration"""
    print("\n⚙️  Checking Django setup...")
    
    try:
        import django
        print(f"  ✅ Django installed - Version {django.get_version()}")
    except ImportError:
        print("  ❌ Django not installed")
        return False
    
    # Check settings
    try:
        os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'schoolmanagement.settings')
        django.setup()
        print("  ✅ Django settings loaded")
    except Exception as e:
        print(f"  ❌ Django setup error: {e}")
        return False
    
    return True

def check_database():
    """Verify database setup"""
    print("\n🗄️  Checking database...")
    
    try:
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        
        # Check tables
        tables = connection.introspection.table_names()
        required_tables = ['portal_user', 'auth_user', 'django_migrations']
        
        for table in required_tables:
            if table in tables:
                print(f"  ✅ Table '{table}' exists")
            else:
                print(f"  ❌ Table '{table}' missing")
                return False
        
        # Check user model
        from portal.models import User
        user_count = User.objects.count()
        print(f"  ✅ User model accessible - {user_count} users in database")
        
        return True
    except Exception as e:
        print(f"  ❌ Database error: {e}")
        return False

def check_users():
    """Verify demo users exist"""
    print("\n👥 Checking demo accounts...")
    
    try:
        from portal.models import User
        
        demo_users = {
            'admin': 'ADMIN',
            'teacher': 'TEACHER',
            'student': 'STUDENT',
            'parent': 'PARENT',
        }
        
        all_exist = True
        for username, role in demo_users.items():
            user = User.objects.filter(username=username).first()
            if user and user.role == role:
                print(f"  ✅ {username:<12} ({role})")
            else:
                print(f"  ❌ {username:<12} ({role}) - NOT FOUND")
                all_exist = False
        
        return all_exist
    except Exception as e:
        print(f"  ❌ User check error: {e}")
        return False

def check_urls():
    """Verify URL configuration"""
    print("\n🔗 Checking URL configuration...")
    
    try:
        from django.urls import get_resolver
        from django.urls.exceptions import Resolver404
        
        resolver = get_resolver()
        
        # Check key URLs
        urls_to_check = [
            'portal:login',
            'portal:logout',
            'portal:dashboard',
        ]
        
        all_exist = True
        for url_name in urls_to_check:
            try:
                url = resolver.reverse(url_name)
                print(f"  ✅ URL '{url_name}' → {url}")
            except Resolver404:
                print(f"  ❌ URL '{url_name}' NOT FOUND")
                all_exist = False
        
        return all_exist
    except Exception as e:
        print(f"  ❌ URL check error: {e}")
        return False

def check_permissions():
    """Check file permissions"""
    print("\n🔐 Checking file permissions...")
    
    try:
        # Check if we can write to media directory
        media_dir = Path('media')
        if not media_dir.exists():
            media_dir.mkdir(exist_ok=True)
        
        test_file = media_dir / '.write_test'
        test_file.write_text('test')
        test_file.unlink()
        print("  ✅ Write permissions for media/")
        
        return True
    except PermissionError:
        print("  ❌ Cannot write to media/ - permission denied")
        return False

def check_settings():
    """Verify key settings"""
    print("\n⚙️  Checking Django settings...")
    
    try:
        from django.conf import settings
        
        checks = {
            'AUTH_USER_MODEL': ('portal.User', 'Custom user model'),
            'DEBUG': (True, 'Debug mode'),
            'LOGIN_URL': ('portal:login', 'Login URL'),
            'MEDIA_URL': ('media/', 'Media URL'),
        }
        
        all_correct = True
        for setting, (expected, description) in checks.items():
            value = getattr(settings, setting, None)
            if value == expected:
                print(f"  ✅ {setting:<20} = {value}")
            else:
                print(f"  ⚠️  {setting:<20} = {value} (expected {expected})")
                # Don't fail for this - some variations are OK
        
        return True
    except Exception as e:
        print(f"  ❌ Settings check error: {e}")
        return False

def main():
    """Run all checks"""
    print("=" * 60)
    print("🔍 School Management System - Verification Report")
    print("=" * 60)
    
    # Change to project directory
    if os.path.exists('manage.py'):
        os.chdir(Path(__file__).parent)
    
    results = {
        'File Structure': check_files(),
        'Django Setup': check_django(),
        'Database': check_database(),
        'Demo Users': check_users(),
        'URLs': check_urls(),
        'File Permissions': check_permissions(),
        'Settings': check_settings(),
    }
    
    # Summary
    print("\n" + "=" * 60)
    print("📊 Summary")
    print("=" * 60)
    
    for check_name, result in results.items():
        status = "✅ PASS" if result else "❌ FAIL"
        print(f"{status:8} - {check_name}")
    
    all_pass = all(results.values())
    
    print("\n" + "=" * 60)
    if all_pass:
        print("✅ All checks passed! The system is ready to use.")
        print("\n🚀 Quick start:")
        print("   python3 manage.py runserver")
        print("   Then visit: http://localhost:8000/login/")
        print("\n📝 Demo Credentials:")
        print("   admin / admin123")
        print("   teacher / mwangi123")
        print("   student / njoroge123")
        print("   parent / kipchoge123")
    else:
        print("❌ Some checks failed. See above for details.")
        print("\n💡 Tips:")
        print("   1. Ensure virtual environment is activated")
        print("   2. Run: python3 manage.py migrate")
        print("   3. Run: python3 manage.py check")
    
    print("=" * 60)
    
    return 0 if all_pass else 1

if __name__ == '__main__':
    sys.exit(main())
