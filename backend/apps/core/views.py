from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny
from rest_framework import viewsets, views, response, status
from apps.core.models import Brawler, Map, Player
from apps.core.serializers import BrawlerSerializer, MapSerializer, PlayerSerializer
from apps.core.permissions import IsSupabaseAuthenticated

class UserLoginView(views.APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        username = request.data.get('username')
        password = request.data.get('password')
        if not username or not password:
            return response.Response(
                {'error': 'Username/Email and password are required.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Support hybrid login by username or email
        from django.db.models import Q
        user_obj = User.objects.filter(Q(username__iexact=username) | Q(email__iexact=username)).first()
        if not user_obj:
            return response.Response(
                {'error': 'Invalid username/email or password.'},
                status=status.HTTP_401_UNAUTHORIZED
            )
            
        user = authenticate(username=user_obj.username, password=password)
        if not user:
            return response.Response(
                {'error': 'Invalid username/email or password.'},
                status=status.HTTP_401_UNAUTHORIZED
            )
            
        token, created = Token.objects.get_or_create(user=user)
        return response.Response({
            'token': token.key,
            'username': user.username
        }, status=status.HTTP_200_OK)

class UserRegisterView(views.APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        email = request.data.get('email') or request.data.get('username')
        password = request.data.get('password')
        if not email or not password:
            return response.Response(
                {'error': 'Email and password are required.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if User.objects.filter(username__iexact=email).exists() or User.objects.filter(email__iexact=email).exists():
            return response.Response(
                {'error': 'Email is already registered.'},
                status=status.HTTP_400_BAD_REQUEST
            )
            
        user = User.objects.create_user(username=email, email=email, password=password)
        
        temp_name = email.split('@')[0] if '@' in email else email
        Player.objects.create(
            user=user,
            supabase_auth_id=f"django-user-{user.id}",
            name=temp_name
        )
        
        token = Token.objects.create(user=user)
        return response.Response({
            'token': token.key,
            'username': user.username
        }, status=status.HTTP_201_CREATED)

class PlayerMeView(views.APIView):
    permission_classes = [IsSupabaseAuthenticated]

    def get(self, request):
        serializer = PlayerSerializer(request.player)
        return response.Response(serializer.data)

    def patch(self, request):
        serializer = PlayerSerializer(request.player, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return response.Response(serializer.data)
        return response.Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

class PlayerDetailView(views.APIView):
    permission_classes = [IsSupabaseAuthenticated]

    def get(self, request, pk):
        player = None
        if isinstance(pk, int) or (isinstance(pk, str) and pk.isdigit()):
            player = Player.objects.filter(pk=int(pk)).first()
        
        if not player:
            tag = pk
            if not tag.startswith('#'):
                tag = '#' + tag
            player = Player.objects.filter(player_tag__iexact=tag).first()

        if not player:
            return response.Response({'error': 'Player not found.'}, status=status.HTTP_404_NOT_FOUND)

        if player.id == request.player.id:
            return response.Response(PlayerSerializer(player).data)

        user = getattr(request, 'user', None)
        is_site_admin = user and (user.is_staff or user.is_superuser)
        if not is_site_admin:
            try:
                from apps.clubs.models import ClubMember
                my_membership = request.player.club_membership
                target_membership = player.club_membership
                if not (my_membership.club_id == target_membership.club_id and 
                        my_membership.is_approved and my_membership.is_active and
                        target_membership.is_approved and target_membership.is_active):
                    return response.Response({'error': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
            except (AttributeError, ClubMember.DoesNotExist):
                return response.Response({'error': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        return response.Response(PlayerSerializer(player).data)

class BrawlerViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [AllowAny]
    serializer_class = BrawlerSerializer
    queryset = Brawler.objects.all().order_by('name')

class MapViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [AllowAny]
    serializer_class = MapSerializer

    def get_queryset(self):
        queryset = Map.objects.all().order_by('name')
        is_ranked = self.request.query_params.get('is_ranked')
        if is_ranked is not None:
            queryset = queryset.filter(is_ranked=is_ranked.lower() in ['true', '1'])
        
        mode = self.request.query_params.get('mode')
        if mode is not None:
            mode_mappings = {
                'gemgrab': ['gemGrab', 'Gem Grab'],
                'brawlball': ['brawlBall', 'Brawl Ball'],
                'heist': ['heist', 'Heist'],
                'hotzone': ['hotZone', 'Hot Zone'],
                'knockout': ['knockout', 'Knockout'],
                'bounty': ['bounty', 'Bounty'],
            }
            mode_lower = mode.lower()
            if mode_lower in mode_mappings:
                queryset = queryset.filter(mode__in=mode_mappings[mode_lower])
            else:
                queryset = queryset.filter(mode__iexact=mode)
            
        return queryset


def _is_site_admin(request):
    user = getattr(request, 'user', None)
    return bool(user and user.is_authenticated and (user.is_staff or user.is_superuser))


class SiteAdminOverviewView(views.APIView):
    permission_classes = [IsSupabaseAuthenticated]

    def get(self, request):
        if not _is_site_admin(request):
            return response.Response(
                {'error': 'Site administrator privileges required.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        from django.contrib.auth.models import User
        from django.db.models import Count, Max, Q
        from apps.brawlers.models import MetaBrawlerStats, MetaMapStats
        from apps.clubs.models import Club
        from apps.matches.models import Match, SyncLog

        last_map_sync = MetaMapStats.objects.aggregate(latest=Max('last_synced'))['latest']
        last_brawler_sync = MetaBrawlerStats.objects.aggregate(latest=Max('last_synced'))['latest']
        candidates = [dt for dt in (last_map_sync, last_brawler_sync) if dt is not None]
        last_meta_sync = max(candidates).isoformat() if candidates else None

        clubs_qs = Club.objects.annotate(
            approved_members=Count(
                'members',
                filter=Q(members__is_approved=True, members__is_active=True),
            )
        ).order_by('name')

        recent_logs = SyncLog.objects.select_related('player').order_by('-created_at')[:30]

        return response.Response({
            'users_count': User.objects.count(),
            'players_count': Player.objects.count(),
            'matches_count': Match.objects.count(),
            'clubs_count': clubs_qs.count(),
            'meta_brawler_stats_count': MetaBrawlerStats.objects.count(),
            'meta_map_stats_count': MetaMapStats.objects.count(),
            'last_meta_sync': last_meta_sync,
            'clubs': [
                {
                    'id': c.id,
                    'name': c.name,
                    'tag': c.tag,
                    'description': c.description,
                    'members_count': c.approved_members,
                }
                for c in clubs_qs
            ],
            'sync_logs': [
                {
                    'id': log.id,
                    'player_name': log.player.name,
                    'player_tag': log.player.player_tag,
                    'status': log.status,
                    'api_items_count': log.api_items_count,
                    'new_matches_count': log.new_matches_count,
                    'overlap_count': log.overlap_count,
                    'gap_suspected': log.gap_suspected,
                    'error_message': log.error_message,
                    'created_at': log.created_at.isoformat(),
                }
                for log in recent_logs
            ],
        })


class SiteAdminMetaSyncView(views.APIView):
    permission_classes = [IsSupabaseAuthenticated]

    def post(self, request):
        if not _is_site_admin(request):
            return response.Response(
                {'error': 'Site administrator privileges required.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        import os
        import requests
        from django.utils import timezone

        gh_token = os.getenv('GITHUB_ACTIONS_TOKEN', '').strip()
        gh_repo = os.getenv('GITHUB_REPO', 'WalterCM/brawlstats').strip()
        workflow_file = os.getenv('GITHUB_META_WORKFLOW', 'sync_meta.yml').strip()

        if not gh_token:
            return response.Response(
                {
                    'error': (
                        'GITHUB_ACTIONS_TOKEN no está configurado en Vercel. '
                        'Agrégale un token fino con permiso Actions (Read & Write) o ejecuta '
                        'el workflow "Sync Metagame Stats" manualmente desde GitHub Actions.'
                    ),
                    'actions_url': f'https://github.com/{gh_repo}/actions/workflows/{workflow_file}',
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        dispatch_url = f'https://api.github.com/repos/{gh_repo}/actions/workflows/{workflow_file}/dispatches'
        try:
            res = requests.post(
                dispatch_url,
                headers={
                    'Authorization': f'Bearer {gh_token}',
                    'Accept': 'application/vnd.github+json',
                },
                json={'ref': 'master'},
                timeout=8,
            )
        except requests.RequestException as exc:
            return response.Response(
                {'error': f'Error conectando con GitHub Actions: {exc}'},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if res.status_code not in (200, 201, 204):
            return response.Response(
                {'error': f'GitHub API devolvió {res.status_code}: {res.text[:200]}'},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        return response.Response({
            'status': 'dispatched',
            'message': 'Actualización de Metagame iniciada en GitHub Actions. Estará lista en ~30-60s.',
            'synced_at': timezone.now().isoformat(),
            'actions_url': f'https://github.com/{gh_repo}/actions/workflows/{workflow_file}',
        })
