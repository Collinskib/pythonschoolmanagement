from functools import wraps

from django.contrib import messages
from django.shortcuts import redirect


def admin_required(redirect_url='portal:dashboard', error_message=None):
    """Restrict a view to users with the ADMIN role.

    Usage::

        @login_required
        @admin_required()
        def my_view(request): ...

        @login_required
        @admin_required(error_message="Custom denial message")
        def my_other_view(request): ...
    """
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            from .models import User
            if request.user.role != User.Role.ADMIN:
                if error_message:
                    messages.error(request, error_message)
                return redirect(redirect_url)
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorator


def admin_or_class_teacher_required(
    get_student=None,
    redirect_url='portal:dashboard',
    error_message="Access Denied: You are not authorized to perform this action.",
):
    """Allow admins unconditionally; allow class teachers only for their stream.

    ``get_student`` is an optional callable ``(request, *args, **kwargs) -> Student | None``
    used to determine whether the teacher's assigned stream matches the student's stream.
    When omitted, any class teacher with an assigned stream is allowed through.
    """
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            from .models import User
            if request.user.role == User.Role.ADMIN:
                return view_func(request, *args, **kwargs)
            teacher = getattr(request.user, 'teacher_profile', None)
            if not teacher or not teacher.is_class_teacher or not teacher.assigned_stream:
                messages.error(request, error_message)
                return redirect(redirect_url)
            if get_student is not None:
                student = get_student(request, *args, **kwargs)
                if student and teacher.assigned_stream_id != student.stream_id:
                    messages.error(request, error_message)
                    return redirect(redirect_url)
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorator
