from io import BytesIO
import tempfile

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from .models import Profile


class ProfileFeatureTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.test_username = "floor_manager"
        self.test_password = "ComplexPassword123!"
        self.user = User.objects.create_user(
            username=self.test_username,
            password=self.test_password,
        )

    def test_profile_requires_login(self):
        response = self.client.get(reverse('profile:profile'))
        self.assertRedirects(response, f"{reverse('login:login')}?next={reverse('profile:profile')}")

    def test_profile_page_loads_for_authenticated_user(self):
        self.client.login(username=self.test_username, password=self.test_password)
        response = self.client.get(reverse('profile:profile'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'profile/profile.html')
        self.assertContains(response, self.test_username)

    def test_profile_update_persists_to_database(self):
        self.client.login(username=self.test_username, password=self.test_password)
        response = self.client.post(reverse('profile:profile'), {
            'full_name': 'Jordan Reyes',
            'bio': 'Floor manager on weekend shifts.',
        })
        self.assertRedirects(response, reverse('profile:profile'))

        profile = Profile.objects.get(user=self.user)
        self.assertEqual(profile.full_name, 'Jordan Reyes')
        self.assertEqual(profile.bio, 'Floor manager on weekend shifts.')

    def test_profile_image_upload_uses_root_relative_media_url(self):
        self.client.login(username=self.test_username, password=self.test_password)
        buffer = BytesIO()
        Image.new('RGB', (16, 16), color=(120, 60, 200)).save(buffer, format='PNG')
        avatar = SimpleUploadedFile('avatar.png', buffer.getvalue(), content_type='image/png')

        with tempfile.TemporaryDirectory() as tmpdir:
            with override_settings(MEDIA_ROOT=tmpdir):
                response = self.client.post(
                    reverse('profile:profile'),
                    {
                        'full_name': 'Jordan Reyes',
                        'bio': 'VIP Host',
                        'profile_image': avatar,
                    },
                )
                self.assertRedirects(response, reverse('profile:profile'))

                profile = Profile.objects.get(user=self.user)
                self.assertTrue(profile.profile_image.url.startswith('/media/profile/'))

                page = self.client.get(reverse('profile:profile'))
                self.assertContains(page, f'src="{profile.profile_image.url}"')
