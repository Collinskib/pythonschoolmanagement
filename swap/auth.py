import jwt
import datetime
from functools import wraps
from django.conf import settings
from django.http import JsonResponse

from .models import SwapperUser

JWT_ALGORITHM = getattr(settings, 'SWAP_JWT_ALGORITHM', 'HS256')
JWT_EXP_SECONDS = getattr(settings, 'SWAP_JWT_EXP_SECONDS', 60 * 60 * 24 * 30)  # default 30 days


def _ensure_str(token_or_bytes):
    if isinstance(token_or_bytes, bytes):
        return token_or_bytes.decode('utf-8')
    return token_or_bytes


def issue_swap_token(swapper: SwapperUser) -> str:
    now = datetime.datetime.utcnow()
    payload = {
        'sub': str(swapper.pk),
        'scope': 'teacher_swap',
        'iat': now,
        'exp': now + datetime.timedelta(seconds=JWT_EXP_SECONDS),
        'typ': 'access',
    }
    token = jwt.encode(payload, settings.SECRET_KEY, algorithm=JWT_ALGORITHM)
    return _ensure_str(token)


def decode_swap_token(token: str) -> dict:
    return jwt.decode(token, settings.SECRET_KEY, algorithms=[JWT_ALGORITHM])


def require_swapper_auth(view_func):
    """Decorator that enforces JWT bearer token with 'teacher_swap' scope.
    Attaches the active SwapperUser instance to request.swapper on success.
    Returns JSON responses with appropriate status codes on failure.
    """
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        auth = request.META.get('HTTP_AUTHORIZATION', '')
        if not auth or not auth.startswith('Bearer '):
            return JsonResponse({'detail': 'authorization_required'}, status=401)
        token = auth.split(' ', 1)[1].strip()
        try:
            payload = decode_swap_token(token)
        except jwt.ExpiredSignatureError:
            return JsonResponse({'detail': 'token_expired'}, status=401)
        except jwt.InvalidTokenError:
            return JsonResponse({'detail': 'invalid_token'}, status=401)

        scope = payload.get('scope')
        if scope != 'teacher_swap':
            return JsonResponse({'detail': 'insufficient_scope'}, status=403)

        user_id = payload.get('sub')
        if not user_id:
            return JsonResponse({'detail': 'invalid_token_payload'}, status=401)
        try:
            swapper = SwapperUser.objects.get(pk=user_id)
        except SwapperUser.DoesNotExist:
            return JsonResponse({'detail': 'user_not_found'}, status=401)

        # Attach the active swapper profile to the request for downstream handlers
        request.swapper = swapper
        return view_func(request, *args, **kwargs)

    return _wrapped
