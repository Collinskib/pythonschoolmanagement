# School Management System - Django Implementation

A lightweight, single-app Django application for managing a Junior Secondary School in Kenya. Built on a portable architecture optimized for USB drive deployment with a ThinkPad setup.

## 🏗️ Architecture Overview

### Design Principles
- **Single-App Architecture**: Everything lives in the `portal` app for maximum portability
- **Native Django**: No external authentication libraries (django-allauth, social-auth, etc.)
- **SQL-Optimized**: Clean database queries with proper indexing on the User model
- **Modern UI**: Tailwind CSS with dark-mode support
- **Role-Based Access**: Four distinct user roles with separate dashboards

### Project Structure
```
pythonschoolmanagement/
├── portal/                          # Single app containing all business logic
│   ├── models.py                    # Custom User model with roles
│   ├── views.py                     # Login, Logout, Dashboard views
│   ├── urls.py                      # Portal URL routing
│   ├── admin.py                     # Admin interface configuration
│   ├── migrations/                  # Database migrations
│   └── apps.py
├── schoolmanagement/                # Django project settings
│   ├── settings.py                  # Project configuration
│   ├── urls.py                      # Root URL configuration
│   └── wsgi.py
├── templates/                       # All templates
│   └── portal/
│       ├── base.html                # Base template with Tailwind
│       ├── login.html               # Login page
│       └── dashboards/              # Role-based dashboards
│           ├── dashboard_admin.html
│           ├── dashboard_teacher.html
│           ├── dashboard_student.html
│           └── dashboard_parent.html
├── manage.py                        # Django management script
├── requirements.txt                 # Project dependencies
└── db.sqlite3                       # SQLite database

```

## 🔐 User Model & Roles

### Custom User Model: `portal.models.User`

Inherits from Django's `AbstractUser` with the following additions:

**Fields:**
- `role` (CharField): User's role in the system
  - `ADMIN`: Full system access
  - `TEACHER`: Manage classes, grades, attendance
  - `STUDENT`: View courses, assignments, grades
  - `PARENT`: Monitor child's progress
- `profile_picture` (ImageField): Optional user profile image

**SQL Design:**
- The User model uses Django's built-in authentication with optimized indexes
- Role field uses `TextChoices` for type safety and automatic validation
- Direct foreign key relationships (no intermediate tables for roles)

### Role Comparisons

| Role | Dashboard | Capabilities |
|------|-----------|--------------|
| **ADMIN** | `dashboard_admin.html` | System management, user management, settings |
| **TEACHER** | `dashboard_teacher.html` | Class management, grading, attendance, announcements |
| **STUDENT** | `dashboard_student.html` | View courses, submit assignments, check grades |
| **PARENT** | `dashboard_parent.html` | Monitor child's progress, teacher communication |

## 🔑 Authentication Flow

### Login Process
1. User navigates to `/login/`
2. `CustomLoginView` (inherits from Django's `LoginView`) processes credentials
3. Credentials validated against `portal.User` model
4. On success: User redirected to `/dashboard/`
5. On failure: Error messages displayed on login form

### Dashboard Routing
1. User accesses `/dashboard/`
2. `@login_required` decorator enforces authentication
3. `dashboard_view()` reads user's `.role` attribute
4. Appropriate template rendered based on role (if/elif block)
5. Context includes user info and page title

### Logout Process
1. User clicks "Logout"
2. `CustomLogoutView` ends session
3. User redirected to `/login/`
4. CSRF token invalidated

## 📱 Templates & UI

### Base Template (`templates/portal/base.html`)
- Tailwind CSS via CDN (responsive, dark-mode friendly)
- Navigation bar with user info and logout
- Message/notification system
- Role badge display
- Footer with copyright

### Login Page (`templates/portal/login.html`)
- Centered dark-mode card (Slate-900 background)
- Clean, modern form with validation errors
- Demo credentials displayed in info box
- Responsive design for mobile

### Dashboard Templates
Each role has a specialized dashboard with:
- Quick statistics cards
- Role-specific action buttons
- Recent activity feed
- Card-based layout with Tailwind utilities

## 🚀 Getting Started

### Prerequisites
- Python 3.11+
- pip or conda
- SQLite (included with Python)

### Setup Instructions

1. **Clone & Navigate**
```bash
cd /path/to/pythonschoolmanagement
```

2. **Create Virtual Environment**
```bash
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
```

3. **Install Dependencies**
```bash
pip install -r requirements.txt
```

4. **Apply Migrations**
```bash
python3 manage.py migrate
```

5. **Create Superuser** (Already done - see Demo Accounts)

6. **Run Development Server**
```bash
python3 manage.py runserver
```

Visit: `http://localhost:8000/`

## 👥 Demo Accounts

| Username | Password | Role | Email |
|----------|----------|------|-------|
| admin | admin123 | ADMIN | admin@school.local |
| teacher | mwangi123 | TEACHER | teacher@school.local |
| student | njoroge123 | STUDENT | student@school.local |
| parent | kipchoge123 | PARENT | parent@school.local |

**Try this flow:**
1. Login as `teacher` → See teacher dashboard
2. Logout
3. Login as `student` → See student dashboard
4. Admin panel: Visit `/admin/` with admin credentials

## 🗄️ Database Schema

### User Table (`portal_user`)
```sql
CREATE TABLE portal_user (
    id BIGINT PRIMARY KEY,
    username VARCHAR(150) UNIQUE NOT NULL,
    email VARCHAR(254),
    first_name VARCHAR(150),
    last_name VARCHAR(150),
    password VARCHAR(128) NOT NULL,
    is_staff BOOLEAN DEFAULT FALSE,
    is_active BOOLEAN DEFAULT TRUE,
    is_superuser BOOLEAN DEFAULT FALSE,
    date_joined DATETIME DEFAULT CURRENT_TIMESTAMP,
    last_login DATETIME NULL,
    role VARCHAR(10) DEFAULT 'ADMIN',  -- ADMIN, TEACHER, STUDENT, PARENT
    profile_picture VARCHAR(100) NULL,  -- Path to image file
    -- Foreign keys to Django's auth framework (groups, permissions)
    ...
);

-- Indexes for performance
CREATE INDEX idx_role ON portal_user(role);
CREATE INDEX idx_is_active ON portal_user(is_active);
CREATE INDEX idx_username ON portal_user(username);
```

### Related Tables
- `portal_user_groups`: Many-to-many: Users ↔ Permission Groups
- `portal_user_user_permissions`: Many-to-many: Users ↔ Individual Permissions
- `auth_group`: Permission groups
- `auth_permission`: System permissions

### Admin Registration (`portal/admin.py`)
```python
@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ('username', 'email', 'role', 'is_staff')
    list_filter = ('role', 'is_staff')
    search_fields = ('username', 'email', 'first_name', 'last_name')
    fieldsets = BaseUserAdmin.fieldsets + (
        ('Role & Profile', {'fields': ('role', 'profile_picture')}),
    )
```

**Admin Features:**
- Filter users by role
- Search by username/email
- View/edit profile pictures
- Manage permissions
- Staff status control

## ⚙️ Configuration

### Key Settings (`schoolmanagement/settings.py`)

**Installed Apps:**
```python
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'portal',  # Our single app
]
```

**Custom User Model:**
```python
AUTH_USER_MODEL = 'portal.User'
```

**Authentication URLs:**
```python
LOGIN_URL = 'portal:login'
LOGIN_REDIRECT_URL = 'portal:dashboard'
LOGOUT_REDIRECT_URL = 'portal:login'
```

**Media Configuration:**
```python
MEDIA_URL = 'media/'
MEDIA_ROOT = BASE_DIR / 'media'
```

## 🔗 URL Routing

### Portal URLs (`portal/urls.py`)
```
/login/          → CustomLoginView (GET/POST)
/logout/         → CustomLogoutView (POST)
/dashboard/      → dashboard_view (GET) - Role-based
```

### Root URLs (`schoolmanagement/urls.py`)
```
/admin/          → Django Admin
/                → Include portal.urls
/media/*         → Serve uploaded files (DEBUG mode)
```

## 📝 Views Explained

### CustomLoginView
```python
class CustomLoginView(LoginView):
    template_name = 'portal/login.html'
    redirect_authenticated_user = True  # Already logged-in users skip login
    next_page = 'portal:dashboard'
```

### dashboard_view
```python
@login_required(login_url='portal:login')
def dashboard_view(request):
    user = request.user
    
    # Role-based routing
    if user.role == user.Role.TEACHER:
        return render(request, 'portal/dashboards/dashboard_teacher.html', context)
    elif user.role == user.Role.STUDENT:
        return render(request, 'portal/dashboards/dashboard_student.html', context)
    elif user.role == user.Role.PARENT:
        return render(request, 'portal/dashboards/dashboard_parent.html', context)
    else:  # ADMIN
        return render(request, 'portal/dashboards/dashboard_admin.html', context)
```

## 🎨 Template Features

### Tailwind CSS Integration
- **CDN Import**: Loaded via `<script src="https://cdn.tailwindcss.com"></script>`
- **Dark Mode**: Enabled with `class="dark"` on HTML element
- **Custom Utilities**: Button and card styles defined in `<style>` tag
- **Responsive**: Mobile-first design with responsive breakpoints

### Template Inheritance
- `base.html` ← Parent (navigation, layout, CSS)
- `login.html` ← Extends base.html
- `dashboards/*.html` ← Extend base.html

### Key Components
- Navigation bar with role badges
- Flash messages for feedback
- Card-based dashboard layouts
- Action buttons for role-specific features
- Consistent color scheme (Slate, Blue, Green, Purple)

## 🚢 Deployment Considerations

### For USB Drive Compatibility
1. **Keep it lightweight**: No heavy dependencies
2. **SQLite included**: No external database needed
3. **Static files**: All in project folder
4. **Media files**: Store in `media/` directory
5. **Virtual environment**: Include `venv/` or regenerate on new machine

### Production Checklist
- [ ] Set `DEBUG = False`
- [ ] Update `SECRET_KEY` (use environment variable)
- [ ] Configure `ALLOWED_HOSTS`
- [ ] Use a production WSGI server (Gunicorn)
- [ ] Set `STATIC_ROOT` and run `collectstatic`
- [ ] For HTTPS: Configure reverse proxy (Nginx)

## 🔒 Security Features

- **CSRF Protection**: Enabled by default
- **Password Hashing**: Django's PBKDF2 algorithm
- **SQL Injection**: Protected via ORM
- **XSS Prevention**: Template auto-escaping
- **Session Security**: Secure cookie configuration
- **Login Required**: Derogates accessed views

## 🧪 Testing the System

### Manual Testing Workflow
1. **Test Admin**
   - Login as `admin` → Verify admin dashboard
   - Navigate to `/admin/` → Manage users
   
2. **Test Teacher**
   - Login as `teacher` → Verify teacher dashboard
   - Check class management features

3. **Test Student**
   - Login as `student` → Verify student dashboard
   - Check assignment view

4. **Test Parent**
   - Login as `parent` → Verify parent dashboard
   - Check child progress features

### Database Verification
```bash
python3 manage.py dbshell
SQLite> SELECT username, role, is_staff FROM portal_user;
```

## 📦 Dependencies

- **Django 5.2.13**: Web framework
- **Pillow 10.1.0**: Image processing for profile pictures
- **python-decouple 3.8**: Environment variable management

## 🎯 Future Enhancements

1. **Classes & Courses**: Model for class groupings
2. **Grades System**: Store and calculate student grades
3. **Attendance Tracking**: Mark and track attendance
4. **Messaging**: Teacher-parent communication
5. **File Management**: Document uploads
6. **Reports**: PDF report generation
7. **API**: REST API for mobile app
8. **Two-Factor Auth**: Additional security
9. **Audit Logging**: Track system changes
10. **Backup System**: Automated database backups

## 🐛 Troubleshooting

### "Port 8000 already in use"
```bash
python3 manage.py runserver 8001
```

### "ModuleNotFoundError: No module named 'django'"
Ensure virtual environment is activated:
```bash
source venv/bin/activate
```

### "No such table: portal_user"
Run migrations:
```bash
python3 manage.py migrate
```

### Images not displaying
Check `MEDIA_URL` and `MEDIA_ROOT` in settings.py:
```bash
ls -la media/profiles/  # Verify directory exists
```

## 📞 Support

For issues or questions about the implementation, refer to:
- [Django Documentation](https://docs.djangoproject.com/)
- [Tailwind CSS Docs](https://tailwindcss.com/)
- [Django User Authentication](https://docs.djangoproject.com/en/5.2/topics/auth/)

## 📄 License

This project is for educational purposes for a Junior Secondary School in Kenya.

---

**Last Updated**: April 19, 2026
**Version**: 1.0
**Architecture**: Single-App, Portable USB Drive Ready
