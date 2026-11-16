"""Expose the current user's ops role to every template.

`user_ops_role` drives the role-specific navigation branches in
`navbar_mobile.html` and the staffops sub-navigation.
"""


def ops_context(request):
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return {}
    from .permissions import ops_role
    return {'user_ops_role': ops_role(user)}
