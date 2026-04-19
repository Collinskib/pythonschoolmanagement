# Quick Start Guide - School Management System

## 🚀 Starting the Development Server

```bash
# 1. Navigate to project directory
cd /media/collins/1d8e5071-ffd1-47e8-9c53-b786df44697b/pythonschoolmanagement

# 2. Activate virtual environment
source venv/bin/activate

# 3. Run server (default: localhost:8000)
python3 manage.py runserver

# 4. Open browser
# - Login: http://localhost:8000/login/
# - Admin: http://localhost:8000/admin/
```

## 👤 Test Credentials

| Role | Username | Password |
|------|----------|----------|
| Admin | `admin` | `admin123` |
| Teacher | `teacher` | `mwangi123` |
| Student | `student` | `njoroge123` |
| Parent | `parent` | `kipchoge123` |

## 📂 Important Files

| File | Purpose |
|------|---------|
| `portal/models.py` | Custom User model with roles |
| `portal/views.py` | Login, Logout, Dashboard logic |
| `portal/urls.py` | Portal URL routing |
| `portal/admin.py` | Admin interface configuration |
| `schoolmanagement/settings.py` | Django configuration |
| `schoolmanagement/urls.py` | Root URL configuration |
| `templates/portal/base.html` | Base layout with Tailwind CSS |
| `templates/portal/login.html` | Login page |
| `templates/portal/dashboards/` | Role-specific dashboards |

## 🎯 Key URLs

```
http://localhost:8000/              → Redirects to dashboard (if logged in)
http://localhost:8000/login/        → Login page
http://localhost:8000/dashboard/    → Role-based dashboard (requires login)
http://localhost:8000/logout/       → Logout
http://localhost:8000/admin/        → Django admin (requires staff status)
```

## 🗂️ Project Structure

```
portal/                    ← Main app (handles EVERYTHING)
  models.py               ← Custom User model
  views.py                ← Authentication + Dashboard views
  urls.py                 ← Portal routing
  admin.py                ← Admin configuration
  migrations/             ← Database migration files
  
schoolmanagement/         ← Django project settings
  settings.py             ← Main configuration
  urls.py                 ← Root URL routing
  
templates/                ← All HTML templates
  portal/
    base.html             ← Base layout
    login.html            ← Login page
    dashboards/
      dashboard_admin.html
      dashboard_teacher.html
      dashboard_student.html
      dashboard_parent.html
```

## 💡 How It Works

### 1. User Visits `/login/`
↓
### 2. Django Validates Credentials Against `portal.User` Model
↓
### 3. Login Successful → Redirect to `/dashboard/`
↓
### 4. Dashboard View Checks User's `role` Field
↓
### 5. Render Appropriate Template
```python
if user.role == 'TEACHER':
    return render(request, 'dashboard_teacher.html')
elif user.role == 'STUDENT':
    return render(request, 'dashboard_student.html')
# ... etc
```

## 🔧 Common Commands

```bash
# Create new superuser
python3 manage.py createsuperuser

# Make migrations
python3 manage.py makemigrations

# Apply migrations
python3 manage.py migrate

# Access Django shell
python3 manage.py shell

# Collect static files
python3 manage.py collectstatic

# Create demo data
python3 manage.py shell < populate_data.py
```

## 🐛 Troubleshooting

### Server won't start
```bash
# Check if port 8000 is in use
lsof -i :8000

# Use different port
python3 manage.py runserver 8001
```

### Can't login
```bash
# Check users exist in database
python3 manage.py shell
>>> from portal.models import User
>>> User.objects.all().values('username', 'role')
```

### Missing static files
```bash
# Collect static files
python3 manage.py collectstatic --noinput
```

### Database issues
```bash
# Reset database (⚠️ WARNING: Deletes all data)
rm db.sqlite3
python3 manage.py migrate
python3 manage.py createsuperuser
```

## ✅ What's Included

- ✅ Custom User model with roles
- ✅ Profile picture support (ImageField)
- ✅ Login/Logout views (Class-Based)
- ✅ Role-based dashboard routing
- ✅ Tailwind CSS (dark-mode friendly)
- ✅ Mobile responsive design
- ✅ Admin interface with role filtering
- ✅ Demo accounts for all roles
- ✅ SQL-optimized queries
- ✅ Single-app architecture (portable)

## 📚 Learning Resources

- [Django Documentation](https://docs.djangoproject.com/)
- [Django Authentication](https://docs.djangoproject.com/en/5.2/topics/auth/)
- [Class-Based Views](https://docs.djangoproject.com/en/5.2/topics/class-based-views/)
- [Tailwind CSS](https://tailwindcss.com/docs)

## 🚢 Deployment

For school use (USB drive), keep default settings:
- SQLite database (included)
- DEBUG = True (development)
- All files in one folder

For production deployment, update:
- `DEBUG = False`
- `SECRET_KEY` (use environment variable)
- `ALLOWED_HOSTS = ['your-domain.com']`
- Use PostgreSQL instead of SQLite
- Serve with Gunicorn + Nginx

## 📝 Notes

- No external auth libraries used (native Django)
- Single app keeps codebase lightweight
- Tailwind CSS loaded via CDN (no build step)
- Perfect for portable USB drive setup
- All templates use responsive design
- Database migrations included

---

**Need Help?** Check `IMPLEMENTATION.md` for detailed documentation.
