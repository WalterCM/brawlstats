from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.core.models import Player


class AuthAndPlayerLinkTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_register_creates_player_with_user_fk(self):
        res = self.client.post(
            '/api/auth/register/',
            {'email': 'newplayer@example.com', 'password': 'strong-password-123'},
            format='json',
        )
        self.assertEqual(res.status_code, 201)
        data = res.json()
        self.assertIn('token', data)

        user = User.objects.get(username='newplayer@example.com')
        player = Player.objects.get(user=user)
        self.assertEqual(player.supabase_auth_id, f'django-user-{user.id}')

    def test_middleware_resolves_player_by_user_fk_even_if_auth_id_differs(self):
        user = User.objects.create_user(username='linked_user', password='pw')
        token = Token.objects.create(user=user)
        player = Player.objects.create(
            user=user,
            name='Arc',
            supabase_auth_id='legacy-custom-id',
        )

        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')
        res = self.client.get('/api/players/me/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['id'], player.id)
        self.assertEqual(res.json()['name'], 'Arc')

    @override_settings(ALLOW_LEGACY_HEADER_AUTH=False)
    def test_legacy_header_rejected_when_disabled(self):
        Player.objects.create(name='Victim', supabase_auth_id='django-user-999')
        res = self.client.get(
            '/api/players/me/',
            HTTP_X_SUPABASE_USER_ID='django-user-999',
        )
        self.assertEqual(res.status_code, 401)

    def test_public_catalogs_remain_accessible_without_auth(self):
        self.assertEqual(self.client.get('/api/brawlers/').status_code, 200)
        self.assertEqual(self.client.get('/api/maps/').status_code, 200)

    def test_site_admin_endpoints_require_staff(self):
        normal_user = User.objects.create_user(username='normal_user', password='pw')
        normal_token = Token.objects.create(user=normal_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {normal_token.key}')

        self.assertEqual(self.client.get('/api/site-admin/overview/').status_code, 403)
        self.assertEqual(self.client.post('/api/site-admin/sync-meta/').status_code, 403)

        admin_user = User.objects.create_user(username='admin_user', password='pw', is_staff=True)
        admin_token = Token.objects.create(user=admin_user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {admin_token.key}')

        overview_res = self.client.get('/api/site-admin/overview/')
        self.assertEqual(overview_res.status_code, 200)
        self.assertIn('users_count', overview_res.json())
        self.assertIn('clubs', overview_res.json())

        with self.settings():
            import os
            from unittest.mock import patch

            with patch.dict(os.environ, {'GITHUB_ACTIONS_TOKEN': ''}):
                missing_res = self.client.post('/api/site-admin/sync-meta/')
                self.assertEqual(missing_res.status_code, 400)

            with patch.dict(os.environ, {'GITHUB_ACTIONS_TOKEN': 'fake-gh-pat'}), patch('requests.post') as mock_post:
                mock_post.return_value.status_code = 204
                sync_res = self.client.post('/api/site-admin/sync-meta/')
                self.assertEqual(sync_res.status_code, 200)
                self.assertEqual(sync_res.json()['status'], 'dispatched')
