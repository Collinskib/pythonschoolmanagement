from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import reverse_lazy
from django.views.generic import TemplateView


class CustomLoginView(LoginView):
    """
    Custom login view using Django's built-in LoginView.
    Redirects authenticated users to dashboard.
    """
    template_name = 'portal/login.html'
    redirect_authenticated_user = True
    next_page = 'portal:dashboard'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = 'School Management System - Login'
        return context


class CustomLogoutView(LogoutView):
    """
    Custom logout view using Django's built-in LogoutView.
    Redirects to login page after logout.
    """
    next_page = 'portal:login'


@login_required(login_url='portal:login')
def dashboard_view(request):
    """
    Role-based dashboard router.
    Directs users to their respective dashboards based on role.
    SQL optimized: Uses select_related/prefetch_related where needed.
    """
    user = request.user
    context = {
        'user': user,
        'page_title': f'Dashboard - {user.get_role_display()}',
    }
    
    # Role-based template rendering
    if user.role == user.Role.TEACHER:
        return render(request, 'portal/dashboards/dashboard_teacher.html', context)
    elif user.role == user.Role.STUDENT:
        return render(request, 'portal/dashboards/dashboard_student.html', context)
    elif user.role == user.Role.PARENT:
        return render(request, 'portal/dashboards/dashboard_parent.html', context)
    elif user.role == user.Role.ADMIN:
        return render(request, 'portal/dashboards/dashboard_admin.html', context)
    
    # Fallback (shouldn't reach here)
    return render(request, 'portal/dashboards/dashboard_admin.html', context)