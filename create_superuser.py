import os
import sys
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.conf import settings
from django.contrib.auth import get_user_model

User = get_user_model()
username = (getattr(settings, "ADMIN_USERNAME", "") or "").strip()
password = getattr(settings, "ADMIN_PASSWORD", "") or ""
email = os.environ.get("ADMIN_EMAIL", "").strip()

if not username or not password:
    print(
        "Error: Set ADMIN_USERNAME and ADMIN_PASSWORD environment variables "
        "before running create_superuser.py.",
        file=sys.stderr,
    )
    sys.exit(1)

user, created = User.objects.get_or_create(
    username=username,
    defaults={
        "email": email,
        "is_staff": True,
        "is_superuser": True,
    },
)

user.is_staff = True
user.is_superuser = True
if email:
    user.email = email
user.set_password(password)
user.save()

if created:
    print(f"Superuser '{username}' created successfully.")
else:
    print(f"Superuser '{username}' updated successfully.")
