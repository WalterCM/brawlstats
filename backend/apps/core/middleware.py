from django.conf import settings
from django.utils.deprecation import MiddlewareMixin
from rest_framework.authtoken.models import Token
from apps.core.models import Player

class SupabaseAuthMiddleware(MiddlewareMixin):
    """
    Middleware that resolves the authenticated Player from a DRF Token,
    or (only when ALLOW_LEGACY_HEADER_AUTH is enabled, e.g. in tests)
    falls back to the legacy X-Supabase headers.
    """
    def process_request(self, request):
        # 1. Resolve via Django Auth Token
        auth_header = request.META.get('HTTP_AUTHORIZATION')
        if auth_header and auth_header.startswith('Token '):
            token_key = auth_header.split(' ', 1)[1].strip()
            try:
                token = Token.objects.select_related('user').get(key=token_key)
                request.user = token.user

                player = Player.objects.filter(user=token.user).first()
                if not player:
                    auth_id = f"django-user-{token.user.id}"
                    player = Player.objects.filter(supabase_auth_id=auth_id).first()
                    if player:
                        player.user = token.user
                        player.save(update_fields=['user'])
                    else:
                        player = Player.objects.create(
                            user=token.user,
                            supabase_auth_id=auth_id,
                            name=token.user.username,
                        )

                request.player = player
                return
            except Exception:
                # Catch DoesNotExist or unmigrated DB states during startup
                pass

        # 2. Legacy custom headers (disabled in production; allowed in tests)
        if not getattr(settings, 'ALLOW_LEGACY_HEADER_AUTH', False):
            request.player = None
            return

        supabase_uid = request.META.get('HTTP_X_SUPABASE_USER_ID')
        supabase_name = request.META.get('HTTP_X_SUPABASE_USER_NAME', 'Brawler')

        if supabase_uid:
            player, created = Player.objects.get_or_create(
                supabase_auth_id=supabase_uid,
                defaults={'name': supabase_name}
            )
            # Update name if it changed
            if not created and player.name != supabase_name and supabase_name != 'Brawler':
                player.name = supabase_name
                player.save()
            
            request.player = player
        else:
            request.player = None
