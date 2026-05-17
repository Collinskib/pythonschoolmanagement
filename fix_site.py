import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'schoolmanagement.settings')
django.setup()

from django.contrib.sites.models import Site

def fix_site():
    domain = 'mwalimuease.com'
    name = 'Mwalimu Ease'
    
    site = Site.objects.get(id=1)
    print(f"Current site: {site.domain} ({site.name})")
    
    if site.domain != domain:
        site.domain = domain
        site.name = name
        site.save()
        print(f"Updated site to: {domain}")
    else:
        print("Site domain is already correct.")

if __name__ == "__main__":
    fix_site()
