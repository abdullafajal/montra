import json
import random
from django.http import JsonResponse
from django.views import View
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from django.core.signing import Signer, BadSignature
from django.core.mail import send_mail
from django.conf import settings
from django.contrib.auth.models import User
from .models import ContactMessage, AppVersion
from accounts.models import DeviceToken
from config.firebase import send_push_notification

# Android App Links: which apps may open espere.in links. Keep in step with
# espere-pages/.well-known/assetlinks.json (espere.in itself is served by GitHub Pages; this copy
# answers on the API host).
ASSET_LINKS = [
    {
        "relation": ["delegate_permission/common.handle_all_urls"],
        "target": {
            "namespace": "android_app",
            "package_name": "com.example.espere_app",
            "sha256_cert_fingerprints": [
                "28:9B:58:D0:D1:92:7B:3A:A5:93:66:72:94:BA:66:34:90:50:D7:D4:6A:2A:70:0E:7E:9D:18:D9:CA:E4:0C:72",
                "20:FE:40:7C:25:8D:B2:B8:E8:0D:8C:33:DB:68:38:6E:43:D1:6C:01:71:55:4C:08:38:99:C7:4F:EA:B8:10:EB",
            ],
        },
    },
    {
        "relation": ["delegate_permission/common.handle_all_urls"],
        "target": {
            "namespace": "android_app",
            "package_name": "in.espere.app",
            "sha256_cert_fingerprints": [
                "E2:09:29:32:21:0C:E2:7F:62:93:1F:72:6A:77:8B:96:9D:97:53:AF:AB:8C:FC:44:5F:61:8B:78:3A:FF:80:C7",
                "9E:9F:57:D7:34:CA:F9:C6:A3:BA:D2:D4:C2:CC:F8:5E:05:67:36:CF:86:1A:2A:E9:E3:6E:0A:60:B7:47:E0:91",
                "E6:69:6E:CA:C7:E8:BE:71:C0:87:93:EF:69:D6:A5:C4:CB:D4:B0:64:9C:8A:6F:68:97:37:1B:CE:C9:D0:21:00",
            ],
        },
    },
]


def assetlinks_view(request):
    """Serve the assetlinks.json file for Android App Links (200, JSON, no redirect)."""
    return JsonResponse(ASSET_LINKS, safe=False)


def add_cors(response):
    response["Access-Control-Allow-Origin"] = "*"
    response["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response["Access-Control-Allow-Headers"] = "Content-Type, Authorization, Accept"
    return response

@method_decorator(csrf_exempt, name='dispatch')
class ContactCaptchaAPIView(View):
    def options(self, request, *args, **kwargs):
        return add_cors(JsonResponse({}))

    def get(self, request):
        num1 = random.randint(1, 10)
        num2 = random.randint(1, 10)
        answer = str(num1 + num2)
        question = f"{num1} + {num2} = ?"
        signer = Signer()
        token = signer.sign(answer)
        return add_cors(JsonResponse({"question": question, "token": token}))

@method_decorator(csrf_exempt, name='dispatch')
class ContactSubmitAPIView(View):
    def options(self, request, *args, **kwargs):
        return add_cors(JsonResponse({}))

    def post(self, request):
        try:
            data = json.loads(request.body)
            name = data.get('name', '').strip()
            email = data.get('email', '').strip()
            msg_type = data.get('type', 'support').strip()
            message = data.get('message', '').strip()
            captcha_answer = str(data.get('captcha_answer', '')).strip()
            captcha_token = data.get('captcha_token', '').strip()

            if not all([name, email, message, captcha_answer, captcha_token]):
                return add_cors(JsonResponse({"error": "All fields are required."}, status=400))

            # Verify captcha
            signer = Signer()
            try:
                original = signer.unsign(captcha_token)
                if original != captcha_answer:
                    return add_cors(JsonResponse({"error": "Incorrect captcha answer."}, status=400))
            except BadSignature:
                return add_cors(JsonResponse({"error": "Invalid captcha token."}, status=400))

            # Save message
            contact_msg = ContactMessage.objects.create(
                name=name,
                email=email,
                type=msg_type,
                message=message
            )

            # Notify superadmins
            superadmins = User.objects.filter(is_superuser=True)
            notified_via_push = False
            
            from accounts.notify import notify
            for admin in superadmins:
                title = f"New {contact_msg.get_type_display()}"
                body = f"From: {name}\n{message[:100]}..."
                if notify(admin, title, body, data={"kind": "contact_message"}):
                    notified_via_push = True

            if not notified_via_push and superadmins.exists():
                admin_emails = [admin.email for admin in superadmins if admin.email]
                if admin_emails:
                    subject = f"New {contact_msg.get_type_display()} from {name}"
                    email_body = f"Name: {name}\nEmail: {email}\nType: {contact_msg.get_type_display()}\n\nMessage:\n{message}"
                    send_mail(
                        subject,
                        email_body,
                        settings.DEFAULT_FROM_EMAIL,
                        admin_emails,
                        fail_silently=True,
                    )

            return add_cors(JsonResponse({"status": "success", "message": "Your message has been sent successfully!"}))
        except json.JSONDecodeError:
            return add_cors(JsonResponse({"error": "Invalid JSON."}, status=400))
        except Exception as e:
            return add_cors(JsonResponse({"error": str(e)}, status=500))

@method_decorator(csrf_exempt, name='dispatch')
class AppVersionAPIView(View):
    def options(self, request, *args, **kwargs):
        return add_cors(JsonResponse({}))

    def get(self, request):
        version = AppVersion.objects.filter(is_active=True).order_by('-version_code').first()
        if not version:
            return add_cors(JsonResponse({
                "version_code": 0,
                "version_name": "1.0.0",
                "is_required": False,
                "release_notes": "Bug fixes and performance improvements.",
                "update_url": "https://espere.in/espere.apk"
            }))
        
        return add_cors(JsonResponse({
            "version_code": version.version_code,
            "version_name": version.version_name,
            "is_required": version.is_required,
            "release_notes": version.release_notes,
            "update_url": version.update_url
        }))
