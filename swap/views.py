import json
from django.views.decorators.csrf import csrf_exempt
from django.http import JsonResponse, HttpResponse
from django.db.models import Q, Count
from django.utils import timezone

from .models import SwapperUser, SwapRequest, SwapMessage, OpportunityVacancy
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
    
    school_level = data.get('school_level', SwapperUser.SchoolLevel.PRIMARY)
    subjects = data.get('subjects', '')
    terms_accepted = data.get('terms_accepted', False)

    if not all([full_name, email, password, current_sub_county, preferred_sub_county, terms_accepted]):
        return JsonResponse({'detail': 'all_fields_required_including_terms'}, status=400)

    if SwapperUser.objects.filter(email=email).exists():
        return JsonResponse({'detail': 'email_already_exists'}, status=400)

    swapper = SwapperUser(
        full_name=full_name,
        email=email,
        school_level=school_level,
        current_region=current_region,
        current_county=current_county,
        current_sub_county=current_sub_county,
        preferred_region=preferred_region,
        preferred_county=preferred_county,
        preferred_sub_county=preferred_sub_county,
        terms_accepted=terms_accepted
    )
    swapper.set_password(password)
    swapper.save()

    # Automatically create a swap request upon registration
    SwapRequest.objects.create(
        swapper=swapper,
        school_level=school_level,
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
            'id': swapper.pk,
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
    school_level = request.GET.get('school_level')
    subjects = request.GET.get('subjects')
    
    query = Q()
    if region:
        query &= Q(current_region__iexact=region)
    if county:
        query &= Q(current_county__iexact=county)
    if sub_county:
        query &= Q(current_sub_county__iexact=sub_county)
    if school_level:
        query &= Q(school_level=school_level)
    if subjects:
        query &= Q(subjects__icontains=subjects)
        
    requests = SwapRequest.objects.filter(query).select_related('swapper').prefetch_related('likes').order_by('-created_at')
    
    # Check if user is logged in to show full names
    auth_header = request.META.get('HTTP_AUTHORIZATION', '')
    swapper_user = None
    if auth_header.startswith('Bearer '):
        from .auth import decode_swap_token
        token = auth_header.split(' ')[1]
        try:
            payload = decode_swap_token(token)
            user_id = payload.get('sub')
            if user_id:
                swapper_user = SwapperUser.objects.get(id=user_id)
        except Exception:
            pass
    
    results = []
    for r in requests:
        name = r.swapper.full_name
        user_liked = False
        if swapper_user:
            user_liked = r.likes.filter(id=swapper_user.id).exists()
        else:
            name = blur_name(name)
            
        results.append({
            'id': r.id,
            'swapper_id': r.swapper.id,
            'full_name': name,
            'school_level': r.school_level,
            'school_level_display': r.get_school_level_display(),
            'current_region': r.current_region,
            'current_county': r.current_county,
            'current_sub_county': r.current_sub_county,
            'current_school_name': r.current_school_name,
            'preferred_region': r.preferred_region,
            'preferred_county': r.preferred_county,
            'preferred_sub_county': r.preferred_sub_county,
            'subjects': r.subjects,
            'likes_count': r.likes.count(),
            'user_liked': user_liked,
            'created_at': r.created_at.isoformat()
        })
        
    return JsonResponse({'results': results})


@csrf_exempt
@require_swapper_auth
def swap_api_like(request):
    if request.method != 'POST':
        return JsonResponse({'detail': 'method_not_allowed'}, status=405)
    
    try:
        data = json.loads(request.body.decode('utf-8'))
        request_id = data.get('request_id')
        if not request_id:
            return JsonResponse({'detail': 'request_id_required'}, status=400)
            
        swap_req = SwapRequest.objects.get(id=request_id)
        swapper = request.swapper
        
        if swap_req.likes.filter(id=swapper.id).exists():
            swap_req.likes.remove(swapper)
            liked = False
        else:
            swap_req.likes.add(swapper)
            liked = True
            
        return JsonResponse({
            'liked': liked,
            'likes_count': swap_req.likes.count()
        })
    except SwapRequest.DoesNotExist:
        return JsonResponse({'detail': 'not_found'}, status=404)
    except Exception as e:
        return JsonResponse({'detail': str(e)}, status=400)


@csrf_exempt
@require_swapper_auth
def swap_api_heartbeat(request):
    """Update last_seen and return unread counts/typing status."""
    swapper = request.swapper
    swapper.last_seen = timezone.now()
    swapper.save(update_fields=['last_seen'])
    
    # Optional: cleanup typing status if too old
    SwapperUser.objects.filter(last_typing_at__lt=timezone.now() - timezone.timedelta(seconds=10)).update(typing_to=None)
    
    return JsonResponse({'status': 'ok'})


import re

SCAM_REGEX = re.compile(r'(mpesa|m-pesa|send money|processing fee|payment|deposit|ksh|shillings|pay me)', re.I)

@csrf_exempt
@require_swapper_auth
def swap_api_messages(request):
    swapper = request.swapper
    
    if swapper.is_suspended:
        return JsonResponse({'detail': f'account_suspended: {swapper.suspension_reason}'}, status=403)

    # Update last seen on every message interaction
    swapper.last_seen = timezone.now()
    swapper.save(update_fields=['last_seen'])
    
    if request.method == 'GET':
        peer_id = request.GET.get('peer_id')
        if not peer_id:
            # List conversations with unread counts, pinned status, last seen, and typing status
            
            # Get all peers the user has interacted with (excluding blocked)
            blocked_ids = list(swapper.blocked_users.values_list('id', flat=True))
            blocked_by_ids = list(swapper.blocked_by.values_list('id', flat=True))
            all_blocked = set(blocked_ids + blocked_by_ids)
            
            sent = SwapMessage.objects.filter(sender=swapper).values_list('recipient_id', flat=True)
            received = SwapMessage.objects.filter(recipient=swapper).values_list('sender_id', flat=True)
            peer_ids = set(list(sent) + list(received)) - all_blocked
            
            peers = SwapperUser.objects.filter(id__in=peer_ids)
            
            # Metadata maps
            unread_counts = SwapMessage.objects.filter(
                recipient=swapper, 
                read=False
            ).values('sender_id').annotate(count=Count('id'))
            unread_map = {item['sender_id']: item['count'] for item in unread_counts}
            
            pinned_ids = set(swapper.pinned_peers.values_list('id', flat=True))
            
            results = []
            for p in peers:
                is_typing = False
                if p.typing_to_id == swapper.id and p.last_typing_at and p.last_typing_at > timezone.now() - timezone.timedelta(seconds=10):
                    is_typing = True
                
                last_seen_str = None
                if p.last_seen:
                    if p.last_seen > timezone.now() - timezone.timedelta(minutes=5):
                        last_seen_str = "Online"
                    else:
                        last_seen_str = f"Last seen {p.last_seen.strftime('%H:%M')}"

                results.append({
                    'id': p.id, 
                    'full_name': p.full_name,
                    'unread_count': unread_map.get(p.id, 0),
                    'is_pinned': p.id in pinned_ids,
                    'is_typing': is_typing,
                    'last_seen': last_seen_str
                })
            
            # Sort: Pinned first, then by... (maybe latest message? keeping it simple for now)
            results.sort(key=lambda x: (x['is_pinned'], x['unread_count'] > 0), reverse=True)
            
            return JsonResponse({'conversations': results})
            
        # Specific conversation
        if int(peer_id) in list(swapper.blocked_users.values_list('id', flat=True)):
            return JsonResponse({'messages': [], 'blocked': True})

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
            force_send = data.get('force_send', False)
            
            if not recipient_id or not body:
                return JsonResponse({'detail': 'missing_data'}, status=400)
            
            # 1. Check for Scam Keywords
            if SCAM_REGEX.search(body):
                swapper.scam_warning_count += 1
                if swapper.scam_warning_count >= 3:
                    swapper.is_suspended = True
                    swapper.suspension_reason = "Automated suspension due to multiple financial solicitation warnings."
                    swapper.save()
                    return JsonResponse({'detail': 'account_suspended_for_safety'}, status=403)
                swapper.save()
                return JsonResponse({
                    'detail': 'scam_warning', 
                    'message': 'Our safety system detected financial solicitation. Asking for money is strictly prohibited and will lead to permanent suspension.'
                }, status=403)

            # 2. Check for PII (Phone/Email)
            pii_regex = re.compile(r'(\+?[0-9]{7,15}|[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})')
            if pii_regex.search(body) and not force_send:
                return JsonResponse({
                    'detail': 'pii_warning',
                    'message': 'You are about to share a phone number or email. For your safety, only share contact details after verifying the other teacher.'
                }, status=403)

            if swapper.blocked_users.filter(id=recipient_id).exists() or \
               SwapperUser.objects.get(id=recipient_id).blocked_users.filter(id=swapper.id).exists():
                return JsonResponse({'detail': 'messaging_blocked'}, status=403)

            if str(recipient_id) == str(swapper.id):
                return JsonResponse({'detail': 'cannot_message_self'}, status=400)
                
            msg = SwapMessage.objects.create(
                sender=swapper,
                recipient_id=recipient_id,
                body=body
            )
            return JsonResponse({'status': 'sent', 'message_id': msg.id})
        except Exception as e:
            return JsonResponse({'detail': str(e)}, status=400)


@csrf_exempt
@require_swapper_auth
def swap_api_toggle_block(request):
    if request.method != 'POST': return HttpResponse(status=405)
    try:
        data = json.loads(request.body)
        peer_id = data.get('peer_id')
        peer = SwapperUser.objects.get(id=peer_id)
        if request.swapper.blocked_users.filter(id=peer_id).exists():
            request.swapper.blocked_users.remove(peer)
            blocked = False
        else:
            request.swapper.blocked_users.add(peer)
            blocked = True
        return JsonResponse({'blocked': blocked})
    except Exception as e: return JsonResponse({'detail': str(e)}, status=400)


@csrf_exempt
@require_swapper_auth
def swap_api_toggle_pin(request):
    if request.method != 'POST': return HttpResponse(status=405)
    try:
        data = json.loads(request.body)
        peer_id = data.get('peer_id')
        peer = SwapperUser.objects.get(id=peer_id)
        if request.swapper.pinned_peers.filter(id=peer_id).exists():
            request.swapper.pinned_peers.remove(peer)
            pinned = False
        else:
            request.swapper.pinned_peers.add(peer)
            pinned = True
        return JsonResponse({'pinned': pinned})
    except Exception as e: return JsonResponse({'detail': str(e)}, status=400)


@csrf_exempt
@require_swapper_auth
def swap_api_typing_status(request):
    if request.method != 'POST': return HttpResponse(status=405)
    try:
        data = json.loads(request.body)
        recipient_id = data.get('recipient_id')
        is_typing = data.get('is_typing', False)
        
        swapper = request.swapper
        if is_typing:
            swapper.typing_to_id = recipient_id
            swapper.last_typing_at = timezone.now()
        else:
            swapper.typing_to = None
        swapper.save(update_fields=['typing_to', 'last_typing_at'])
        return JsonResponse({'status': 'ok'})
    except Exception as e: return JsonResponse({'detail': str(e)}, status=400)


@csrf_exempt
@require_swapper_auth
def swap_api_report(request):
    """Report a specific message for safety review."""
    if request.method != 'POST': return HttpResponse(status=405)
    try:
        data = json.loads(request.body)
        message_id = data.get('message_id')
        reason = data.get('reason', 'General safety concern')
        
        from .models import ReportedMessage, SwapMessage
        msg = SwapMessage.objects.get(id=message_id)
        ReportedMessage.objects.create(
            message=msg,
            reporter=request.swapper,
            reason=reason
        )
        return JsonResponse({'status': 'reported'})
    except Exception as e: return JsonResponse({'detail': str(e)}, status=400)


def swap_standards(request):
    """Serves the community standards page."""
    from django.shortcuts import render
    return render(request, 'swap/standards.html')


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

def opportunities_home(request):
    """Vacancies + swap opportunities under the renamed marketplace entry."""
    from django.db.models import Q
    from django.shortcuts import render

    tab = request.GET.get('tab', 'vacancies')
    q = (request.GET.get('q') or '').strip()
    category = request.GET.get('category', 'ALL')
    vacancies = OpportunityVacancy.objects.filter(is_active=True)
    if category in (OpportunityVacancy.Category.TEACHING, OpportunityVacancy.Category.BOM):
        vacancies = vacancies.filter(category=category)
    if q:
        vacancies = vacancies.filter(
            Q(title__icontains=q) | Q(subjects__icontains=q) |
            Q(school_name__icontains=q) | Q(county__icontains=q) |
            Q(posted_by__icontains=q)
        )
    swaps = SwapRequest.objects.select_related('swapper').order_by('-created_at')[:100]
    if tab == 'swap' and q:
        swaps = swaps.filter(
            Q(subjects__icontains=q) | Q(current_school_name__icontains=q) |
            Q(current_county__icontains=q) | Q(preferred_county__icontains=q) |
            Q(swapper__full_name__icontains=q)
        )
    swaps = list(swaps)
    # Same privacy rule as swap_api_requests: surnames stay blurred for
    # anonymous visitors on this crawlable page.
    for s in swaps:
        s.display_name = s.swapper.full_name if request.user.is_authenticated else blur_name(s.swapper.full_name)
    return render(request, 'swap/opportunities.html', {
        'tab': tab, 'q': q, 'category': category,
        'vacancies': vacancies[:100], 'swaps': swaps,
        'teaching_count': OpportunityVacancy.objects.filter(is_active=True, category=OpportunityVacancy.Category.TEACHING).count(),
        'bom_count': OpportunityVacancy.objects.filter(is_active=True, category=OpportunityVacancy.Category.BOM).count(),
    })
