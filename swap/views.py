import json
from django.views.decorators.csrf import csrf_exempt
from django.http import JsonResponse, HttpResponse
from django.db.models import Q
from django.utils import timezone

from .models import SwapperUser, SwapRequest, SwapMessage
from .auth import issue_swap_token, require_swapper_auth
from .locations import KENYA_LOCATIONS


@csrf_exempt
def swap_api_register(request):
    if request.method != 'POST':
        return JsonResponse({'detail': 'method_not_allowed'}, status=405)

    try:
        data = json.loads(request.body.decode('utf-8') or '{}')
    except Exception:
        return JsonResponse({'detail': 'invalid_json'}, status=400)

    full_name = data.get('full_name')
    email = data.get('email', '').strip().lower()
    password = data.get('password')
    
    # Location data from registration
    current_region = data.get('current_region', '')
    current_county = data.get('current_county', '')
    current_sub_county = data.get('current_sub_county', '')
    
    preferred_region = data.get('preferred_region', '')
    preferred_county = data.get('preferred_county', '')
    preferred_sub_county = data.get('preferred_sub_county', '')
    
    subjects = data.get('subjects', '')

    if not all([full_name, email, password, current_sub_county, preferred_sub_county]):
        return JsonResponse({'detail': 'all_fields_required'}, status=400)

    if SwapperUser.objects.filter(email=email).exists():
        return JsonResponse({'detail': 'email_already_exists'}, status=400)

    swapper = SwapperUser(
        full_name=full_name,
        email=email,
        current_region=current_region,
        current_county=current_county,
        current_sub_county=current_sub_county,
        preferred_region=preferred_region,
        preferred_county=preferred_county,
        preferred_sub_county=preferred_sub_county
    )
    swapper.set_password(password)
    swapper.save()

    # Automatically create a swap request upon registration
    SwapRequest.objects.create(
        swapper=swapper,
        current_region=current_region,
        current_county=current_county,
        current_sub_county=current_sub_county,
        preferred_region=preferred_region,
        preferred_county=preferred_county,
        preferred_sub_county=preferred_sub_county,
        subjects=subjects
    )

    token = issue_swap_token(swapper)
    return JsonResponse({
        'token': token,
        'token_type': 'bearer',
        'swapper': {
            'full_name': swapper.full_name,
            'email': swapper.email
        }
    })


@csrf_exempt
def swap_api_login(request):
    if request.method != 'POST':
        return JsonResponse({'detail': 'method_not_allowed'}, status=405)

    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except Exception:
        return JsonResponse({'detail': 'invalid_json'}, status=400)

    email = (payload.get('email') or payload.get('username') or '').strip().lower()
    password = payload.get('password')

    if not email or not password:
        return JsonResponse({'detail': 'email_and_password_required'}, status=400)

    try:
        swapper = SwapperUser.objects.get(email=email)
    except SwapperUser.DoesNotExist:
        return JsonResponse({'detail': 'invalid_credentials'}, status=401)

    if not swapper.check_password(password):
        return JsonResponse({'detail': 'invalid_credentials'}, status=401)

    token = issue_swap_token(swapper)
    return JsonResponse({
        'token': token,
        'token_type': 'bearer',
        'swapper': {
            'id': swapper.pk,
            'full_name': swapper.full_name,
            'email': swapper.email
        }
    })


def swap_api_locations(request):
    return JsonResponse(KENYA_LOCATIONS)


def blur_name(name):
    parts = name.split()
    if len(parts) > 1:
        return f"{parts[0]} {'*' * len(parts[1])}"
    return name


def swap_api_requests(request):
    """List swap requests with optional filtering."""
    region = request.GET.get('region')
    county = request.GET.get('county')
    sub_county = request.GET.get('sub_county')
    
    query = Q()
    if region:
        query &= Q(current_region__iexact=region)
    if county:
        query &= Q(current_county__iexact=county)
    if sub_county:
        query &= Q(current_sub_county__iexact=sub_county)
        
    requests = SwapRequest.objects.filter(query).select_related('swapper').order_by('-created_at')
    
    # Check if user is logged in to show full names
    auth_header = request.META.get('HTTP_AUTHORIZATION', '')
    is_authenticated = False
    if auth_header.startswith('Bearer '):
        is_authenticated = True # Simplified for listing
    
    results = []
    for r in requests:
        name = r.swapper.full_name
        if not is_authenticated:
            name = blur_name(name)
            
        results.append({
            'id': r.id,
            'swapper_id': r.swapper.id,
            'full_name': name,
            'current_region': r.current_region,
            'current_county': r.current_county,
            'current_sub_county': r.current_sub_county,
            'current_school_name': r.current_school_name,
            'preferred_region': r.preferred_region,
            'preferred_county': r.preferred_county,
            'preferred_sub_county': r.preferred_sub_county,
            'subjects': r.subjects,
            'created_at': r.created_at.isoformat()
        })
        
    return JsonResponse({'results': results})


@csrf_exempt
@require_swapper_auth
def swap_api_messages(request):
    swapper = request.swapper
    
    if request.method == 'GET':
        peer_id = request.GET.get('peer_id')
        if not peer_id:
            # List conversations
            sent = SwapMessage.objects.filter(sender=swapper).values_list('recipient_id', flat=True)
            received = SwapMessage.objects.filter(recipient=swapper).values_list('sender_id', flat=True)
            peer_ids = set(list(sent) + list(received))
            peers = SwapperUser.objects.filter(id__in=peer_ids)
            return JsonResponse({
                'conversations': [{'id': p.id, 'full_name': p.full_name} for p in peers]
            })
            
        messages = SwapMessage.objects.filter(
            (Q(sender=swapper) & Q(recipient_id=peer_id)) |
            (Q(sender_id=peer_id) & Q(recipient=swapper))
        ).order_by('sent_at')
        
        # Mark as read
        SwapMessage.objects.filter(recipient=swapper, sender_id=peer_id, read=False).update(read=True)
        
        return JsonResponse({
            'messages': [{
                'id': m.id,
                'sender_id': m.sender_id,
                'recipient_id': m.recipient_id,
                'body': m.body,
                'sent_at': m.sent_at.isoformat(),
                'read': m.read
            } for m in messages]
        })
        
    elif request.method == 'POST':
        try:
            data = json.loads(request.body.decode('utf-8'))
            recipient_id = data.get('recipient_id')
            body = data.get('body')
            
            if not recipient_id or not body:
                return JsonResponse({'detail': 'missing_data'}, status=400)
                
            msg = SwapMessage.objects.create(
                sender=swapper,
                recipient_id=recipient_id,
                body=body
            )
            return JsonResponse({'status': 'sent', 'message_id': msg.id})
        except Exception as e:
            return JsonResponse({'detail': str(e)}, status=400)


def swap_index(request):
    """Serves the main swap application page."""
    # We'll use a template for the React app to keep views clean
    from django.shortcuts import render
    return render(request, 'swap/index.html')


@require_swapper_auth
def swap_profile(request):
    swapper = request.swapper
    return JsonResponse({
        'id': swapper.pk,
        'email': swapper.email, 
        'full_name': swapper.full_name, 
        'phone': swapper.phone,
        'current_sub_county': swapper.current_sub_county,
        'preferred_sub_county': swapper.preferred_sub_county
    })
