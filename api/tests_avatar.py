import shutil
import tempfile

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from api.authentication import APIToken

# A 1x1 PNG.
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)
MEDIA = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=MEDIA, DEBUG=False)
class AvatarFileTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.user = User.objects.create_user("u", "u@example.com", "pw")
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {getattr(APIToken.generate_token(self.user), 'key', APIToken.generate_token(self.user))}"}

    def upload(self):
        r = self.client.post(
            "/api/auth/profile/avatar/",
            {"image": SimpleUploadedFile("me.png", PNG, content_type="image/png")},
            **self.auth,
        )
        self.assertEqual(r.status_code, 200)
        return r.json()["user"]["avatar"]

    def test_photo_is_served_by_the_api_even_without_debug(self):
        path = self.upload()
        self.assertTrue(path.startswith(f"/api/avatar/{self.user.id}/?v="))
        r = self.client.get(path, **self.auth)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "image/png")
        self.assertEqual(b"".join(r.streaming_content), PNG)

    def test_a_new_photo_gets_a_new_address(self):
        first = self.upload()
        second = self.upload()
        self.assertNotEqual(first, second)

    def test_needs_sign_in_and_a_photo(self):
        self.assertEqual(self.client.get(f"/api/avatar/{self.user.id}/").status_code, 401)
        self.assertEqual(self.client.get(f"/api/avatar/{self.user.id}/", **self.auth).status_code, 404)
