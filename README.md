# School Management System - Django Edition

A lightweight, single-app Django application for managing a Junior Secondary School in Kenya. Designed for portability (USB drive) and simplicity, with native Django authentication and role-based dashboards.

## 🎯 Features

- ✅ **Custom User Model** with four roles: Admin, Teacher, Student, Parent
- ✅ **Role-Based Dashboards** - Each user sees their specialized interface
- ✅ **Native Django Auth** - No external libraries (django-allauth, social-auth, etc.)
- ✅ **Modern UI** - Tailwind CSS with dark-mode support
- ✅ **Single-App Architecture** - Everything in `portal` app for portability
- ✅ **SQL-Optimized** - Clean queries with proper indexing
- ✅ **Profile Pictures** - ImageField support for user avatars
- ✅ **Admin Interface** - Full management panel with role filtering
- ✅ **Responsive Design** - Mobile-friendly templates
- ✅ **USB-Ready** - Portable setup for ThinkPad/USB deployment

## 🚀 Quick Start

```bash
# 1. Activate environment
source venv/bin/activate

# 2. Run server
python3 manage.py runserver

# 3. Visit http://localhost:8000/login/
```

**Demo Credentials:**
- Admin: `admin` / `admin123`
- Teacher: `teacher` / `mwangi123`
- Student: `student` / `njoroge123`
- Parent: `parent` / `kipchoge123`

See **QUICKSTART.md** for detailed setup instructions.

## 📁 Project Structure

```
portal/                          # Single app (models, views, URLs, admin)
├── models.py                    # Custom User model
├── views.py                     # Login, Logout, Dashboard
├── urls.py                      # Portal routing
├── admin.py                     # Admin configuration
└── migrations/                  # Database migrations

schoolmanagement/                # Django project config
├── settings.py                  # Core settings
└── urls.py                      # Root URLs

templates/portal/                # All HTML templates
├── base.html                    # Layout with Tailwind
├── login.html                   # Login page
└── dashboards/                  # Role dashboards
    ├── dashboard_admin.html
    ├── dashboard_teacher.html
    ├── dashboard_student.html
    └── dashboard_parent.html

IMPLEMENTATION.md                # Detailed documentation
QUICKSTART.md                    # Setup guide
db.sqlite3                       # SQLite database
requirements.txt                 # Dependencies
```

## 🔐 User Roles

| Role | Dashboard | Access |
|------|-----------|--------|
| **Admin** | System management, user management, settings | Full system access |
| **Teacher** | Class management, grading, attendance | Manage classes & students |
| **Student** | View courses, assignments, grades | Personal dashboard |
| **Parent** | Monitor child, teacher communication | Child's progress |

## 🔑 Authentication Flow

```
User → Login Page → Credentials Check → Dashboard Redirect
  ↓
  Dashboard View Checks Role → Render Appropriate Template
  ↓
  Template displays role-specific interface
```

## 💻 Technology Stack

- **Django 5.2.13** - Web framework
- **SQLite** - Database (included, portable)
- **Tailwind CSS** - Styling via CDN
- **Pillow** - Image processing
- **Python 3.11+** - Language

## 🛠️ Key Implementation Details

### Custom User Model
```python
class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "ADMIN"
        TEACHER = "TEACHER"
        STUDENT = "STUDENT"
        PARENT = "PARENT"
    
    role = models.CharField(max_length=10, choices=Role.choices)
    profile_picture = models.ImageField(upload_to='profiles/', null=True)
```

### Views (Class-Based & Function-Based)
- `CustomLoginView` - Inherits Django's LoginView
- `CustomLogoutView` - Built-in logout with redirect
- `dashboard_view()` - Role-based template routing

### Role-Based Routing
```python
@login_required(login_url='portal:login')
def dashboard_view(request):
    if request.user.role == User.Role.TEACHER:
        return render(request, 'portal/dashboards/dashboard_teacher.html')
    # ... etc
```

## 🎨 UI/UX Features

- **Dark Mode Friendly** - Slate-900 backgrounds on login page
- **Responsive Layout** - Mobile-first Tailwind design
- **Accessible Forms** - Proper labels, error handling
- **Professional Cards** - Organized dashboard layouts
- **Quick Stats** - KPI displays for each role
- **Role Badges** - Visual role indication in navbar

## 📊 Database

**User Table** (`portal_user`)
- Extends Django's auth_user
- Indexed by: role, is_active, username
- Optimized for queries by role

**Related Tables**
- `portal_user_groups` - User group memberships
- `portal_user_user_permissions` - Individual permissions
- Django auth tables - Standard authentication

## ✅ Admin Panel

Access at `/admin/` with superuser credentials:
- Filter users by role
- Search by username/email
- Manage profile pictures
- Control staff status
- Assign permissions

## 🚢 Deployment

### Development
```bash
python3 manage.py runserver
```

### Production
- Set `DEBUG = False`
- Use environment variable for `SECRET_KEY`
- Deploy with Gunicorn + Nginx
- Use PostgreSQL instead of SQLite
- Enable HTTPS

### USB/Portable Setup
- SQLite database stays with project
- All files in single folder
- No external dependencies beyond Python
- Ready for ThinkPad or USB drive

## 📚 Documentation

- **IMPLEMENTATION.md** - Complete technical documentation
- **QUICKSTART.md** - Setup and quick reference guide
- **Django Docs** - [https://docs.djangoproject.com/](https://docs.djangoproject.com/)

## 🐛 Common Issues

| Issue | Solution |
|-------|----------|
| Port 8000 in use | `python3 manage.py runserver 8001` |
| venv not activated | `source venv/bin/activate` |
| Module not found | Ensure venv is activated and dependencies installed |
| Migration issues | Run `python3 manage.py migrate` |
| No tables in DB | Run `python3 manage.py migrate` after sync |

## 📝 Demo Accounts

All accounts are pre-created and ready to use:

```python
# Create more users
python3 manage.py shell
>>> from portal.models import User
>>> User.objects.create_user(
...     username='newuser',
...     password='password123',
...     email='user@school.local',
...     role=User.Role.STUDENT
... )
```

## 🎓 Educational Purpose

This system is designed for:
- Junior Secondary Schools in Kenya
- Educational institution management
- Student progress tracking
- Teacher-parent communication
- Administrative oversight

## 📄 License

Educational project for school management.

## 🙋 Support

For detailed help, see:
- `IMPLEMENTATION.md` - Architecture & design
- `QUICKSTART.md` - Setup & usage
- [Django Documentation](https://docs.djangoproject.com/)

---

**Version:** 1.0  
**Architecture:** Single-App Django  
**Status:** Production Ready  
**Last Updated:** April 19, 2026