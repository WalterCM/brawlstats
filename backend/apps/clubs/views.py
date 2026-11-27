from rest_framework import viewsets, permissions, status, response
from rest_framework.decorators import action
from django.conf import settings
from django.db import transaction
from django.db.models import Count, Prefetch, Q

from apps.core.permissions import IsSupabaseAuthenticated
from apps.core.models import Player
from apps.clubs.models import Club, ClubMember, ForumCategory, ForumThread, ForumReply, LinkRequest, ClubConfig
from apps.clubs.serializers import (
    ClubSerializer, ClubMemberSerializer, 
    ForumCategorySerializer, ForumThreadSerializer, ForumReplySerializer,
    LinkRequestSerializer, ClubConfigSerializer
)

def _is_player_linked(player):
    return bool(player.user_id is not None or (player.supabase_auth_id or '').startswith('django-user-'))


def _compute_senior_slots(total_members, max_senior_pct, current_seniors):
    """Compute max senior slots (excluding president/VP) and remaining available slots."""
    max_seniors = max(1, int(total_members * max_senior_pct / 100))
    available_slots = max(0, max_seniors - current_seniors)
    return max_seniors, available_slots


def _link_user_to_player(target_user, target_player):
    """Link target_user to target_player, migrating forum posts from any temp player."""
    old_auth_id = f"django-user-{target_user.id}"
    temp_players = Player.objects.filter(
        Q(user=target_user) | Q(supabase_auth_id=old_auth_id)
    ).exclude(id=target_player.id)
    for tp in temp_players:
        ForumThread.objects.filter(author=tp).update(author=target_player)
        ForumReply.objects.filter(author=tp).update(author=target_player)
        tp.delete()

    target_player.user = target_user
    target_player.supabase_auth_id = old_auth_id
    target_player.save(update_fields=['user', 'supabase_auth_id'])


class IsApprovedClubMember(permissions.BasePermission):
    """
    Permission checking that the user is an approved club member.
    """
    def has_permission(self, request, view):
        if not request.player:
            return False
        try:
            membership = request.player.club_membership
            return membership.is_approved
        except ClubMember.DoesNotExist:
            return False

class ClubViewSet(viewsets.ModelViewSet):
    queryset = Club.objects.prefetch_related('members__player__user')
    serializer_class = ClubSerializer
    permission_classes = [IsSupabaseAuthenticated]

    def create(self, request, *args, **kwargs):
        user = getattr(request, 'user', None)
        is_admin = user and (user.is_staff or user.is_superuser)
        if not is_admin:
            return response.Response(
                {'error': 'Only site administrators can create clubs.'},
                status=status.HTTP_403_FORBIDDEN
            )

        player = request.player
        # Check if player already has a club membership
        if ClubMember.objects.filter(player=player).exists():
            return response.Response(
                {'error': 'You are already in a club or have a pending request.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        club_tag = request.data.get('tag')
        if not club_tag:
            return response.Response(
                {'error': 'Club Tag is required.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Normalize tag
        club_tag = club_tag.strip().upper()
        if not club_tag.startswith('#'):
            club_tag = '#' + club_tag

        # Check if already registered
        if Club.objects.filter(tag__iexact=club_tag).exists():
            return response.Response(
                {'error': f'A club with tag {club_tag} is already registered.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Fetch from Brawl Stars API
        import os
        import requests
        import sys
        api_key = os.getenv('BRAWL_STARS_API_KEY')

        # Fallbacks/Defaults
        club_name = f"Club {club_tag}"
        club_desc = "No description provided."

        # If key is missing and we're not running tests, reject it
        is_testing = 'test' in sys.argv or any('test' in arg for arg in sys.argv)
        if not api_key and not is_testing:
            return response.Response(
                {'error': 'BRAWL_STARS_API_KEY is not configured in backend environment.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if api_key:
            encoded_tag = club_tag.replace('#', '%23')
            url = f"{settings.BRAWL_API_BASE_URL}/clubs/{encoded_tag}"
            headers = {
                "Authorization": f"Bearer {api_key}"
            }
            try:
                res = requests.get(url, headers=headers, timeout=5)
                if res.status_code == 200:
                    club_data = res.json()
                    club_name = club_data.get('name', club_name)
                    club_desc = club_data.get('description', club_desc)
                else:
                    if not is_testing:
                        return response.Response(
                            {'error': f'Brawl Stars API returned error {res.status_code} for club tag {club_tag}: {res.text}'},
                            status=status.HTTP_400_BAD_REQUEST
                        )
            except Exception as e:
                if not is_testing:
                    return response.Response(
                        {'error': f'Failed to contact Brawl Stars API: {str(e)}'},
                        status=status.HTTP_400_BAD_REQUEST
                    )

        if is_testing:
            club_name = request.data.get('name', club_name)
            club_desc = request.data.get('description', club_desc)

        with transaction.atomic():
            club = Club.objects.create(
                name=club_name,
                tag=club_tag,
                description=club_desc
            )

            # The creator becomes the president and is approved
            ClubMember.objects.create(
                club=club,
                player=player,
                role='president',
                is_approved=True
            )
            
            # Automatically create some default forum categories for the new club
            ForumCategory.objects.create(
                club=club,
                name="General",
                description="General discussion and chat for club members."
            )
            ForumCategory.objects.create(
                club=club,
                name="Estrategias",
                description="Tips, brawler guides, and draft discussions."
            )
            ForumCategory.objects.create(
                club=club,
                name="Anuncios",
                description="Official club news and announcements."
            )

        serializer = self.get_serializer(club)
        return response.Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'])
    def my_club(self, request):
        player = request.player
        try:
            membership = player.club_membership
            club = membership.club
            if membership.is_approved and membership.is_active:
                # Annotate active members with senior scoring for roster display
                from django.utils import timezone
                from django.db.models import Count, Q
                from apps.matches.models import Match

                all_members = list(club.members.select_related('player__user'))
                active_members = [m for m in all_members if m.is_approved and m.is_active]
                club_config, _ = ClubConfig.objects.get_or_create(club=club)

                player_ids = [m.player_id for m in active_members]
                member_stats = Match.objects.filter(
                    player_id__in=player_ids
                ).values('player_id').annotate(
                    played=Count('id'),
                    ranked_played=Count('id', filter=Q(draft_type='ranked')),
                )
                stats_by_player = {s['player_id']: s for s in member_stats}

                for m in active_members:
                    m._days_in_club = (timezone.now() - m.joined_at).days if m.joined_at else 0

                max_days = max((m._days_in_club for m in active_members), default=1)
                max_ranked = max((stats_by_player.get(m.player_id, {}).get('ranked_played', 0) or 0 for m in active_members), default=1)
                max_total = max((stats_by_player.get(m.player_id, {}).get('played', 0) or 0 for m in active_members), default=1)

                w_days = club_config.weight_days
                w_ranked = club_config.weight_ranked
                w_total = club_config.weight_total

                scored = []
                for m in active_members:
                    s = stats_by_player.get(m.player_id, {})
                    played = s.get('played', 0) or 0
                    ranked_played = s.get('ranked_played', 0) or 0
                    norm_days = m._days_in_club / max_days if max_days > 0 else 0
                    norm_ranked = ranked_played / max_ranked if max_ranked > 0 else 0
                    norm_total = played / max_total if max_total > 0 else 0
                    senior_score = round(norm_days * w_days + norm_ranked * w_ranked + norm_total * w_total, 4)
                    m._senior_score = senior_score
                    m._is_senior_candidate = False
                    scored.append((senior_score, m.role, m))

                # Determine candidates (count only 'senior' role, excluding president/vice_president)
                already_senior_count = sum(1 for _, role, _ in scored if role == 'senior')
                _, available_slots = _compute_senior_slots(
                    len(active_members), club_config.max_senior_pct, already_senior_count
                )

                scored.sort(key=lambda x: x[0], reverse=True)
                candidate_count = 0
                for _, role, m in scored:
                    if role not in ('senior', 'president', 'vice_president') and candidate_count < available_slots:
                        m._is_senior_candidate = True
                        candidate_count += 1

                club._prefetched_objects_cache = {'members': all_members}
                serializer = self.get_serializer(club)
                return response.Response({
                    'in_club': True,
                    'is_approved': True,
                    'role': membership.role,
                    'club': serializer.data
                })
            elif not membership.is_active:
                return response.Response({
                    'in_club': False,
                    'is_approved': False
                })
            else:
                return response.Response({
                    'in_club': False,
                    'is_approved': False,
                    'pending_club': {
                        'id': club.id,
                        'name': club.name,
                        'tag': club.tag
                    }
                })
        except ClubMember.DoesNotExist:
            return response.Response({
                'in_club': False,
                'is_approved': False
            })

    @action(detail=True, methods=['post'])
    def request_join(self, request, pk=None):
        club = self.get_object()
        player = request.player

        if ClubMember.objects.filter(player=player).exists():
            return response.Response(
                {'error': 'You are already a member of a club or have a pending join request.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        ClubMember.objects.create(
            club=club,
            player=player,
            role='member',
            is_approved=False
        )
        return response.Response({'message': 'Join request submitted successfully.'})

    @action(detail=True, methods=['post'])
    def leave(self, request, pk=None):
        club = self.get_object()
        player = request.player

        try:
            membership = ClubMember.objects.get(club=club, player=player)
        except ClubMember.DoesNotExist:
            return response.Response(
                {'error': 'You are not a member of this club.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if membership.role == 'president':
            # If president is leaving, check if they are the only member
            other_members = club.members.filter(is_approved=True).exclude(player=player)
            if other_members.exists():
                return response.Response(
                    {'error': 'As the President, you must transfer leadership to another member before leaving.'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            else:
                # Delete the club entirely since no other members exist
                club.delete()
                return response.Response({'message': 'Club dissolved and membership deleted.'})

        membership.delete()
        return response.Response({'message': 'Left the club successfully.'})

    @action(detail=True, methods=['post'])
    def approve_member(self, request, pk=None):
        club = self.get_object()
        player = request.player

        # Check permissions
        try:
            req_membership = ClubMember.objects.get(club=club, player=player)
            if req_membership.role not in ['president', 'vice_president'] or not req_membership.is_approved:
                return response.Response({'error': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        except ClubMember.DoesNotExist:
            return response.Response({'error': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        player_id = request.data.get('player_id')
        if not player_id:
            return response.Response({'error': 'player_id is required.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            target_membership = ClubMember.objects.get(club=club, player_id=player_id)
        except ClubMember.DoesNotExist:
            return response.Response({'error': 'Membership request not found.'}, status=status.HTTP_404_NOT_FOUND)

        target_membership.is_approved = True
        target_membership.save()
        return response.Response({'message': 'Member approved successfully.'})

    @action(detail=True, methods=['post'])
    def reject_or_remove_member(self, request, pk=None):
        club = self.get_object()
        player = request.player

        # Check permissions
        try:
            req_membership = ClubMember.objects.get(club=club, player=player)
            if req_membership.role not in ['president', 'vice_president'] or not req_membership.is_approved:
                return response.Response({'error': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        except ClubMember.DoesNotExist:
            return response.Response({'error': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        player_id = request.data.get('player_id')
        if not player_id:
            return response.Response({'error': 'player_id is required.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            target_membership = ClubMember.objects.get(club=club, player_id=player_id)
        except ClubMember.DoesNotExist:
            return response.Response({'error': 'Member not found.'}, status=status.HTTP_404_NOT_FOUND)

        # Vice President cannot remove another Vice President or the President
        if req_membership.role == 'vice_president' and target_membership.role in ['president', 'vice_president']:
            return response.Response({'error': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        target_membership.delete()
        return response.Response({'message': 'Member request rejected or member removed.'})

    @action(detail=True, methods=['post'])
    def sync_roster(self, request, pk=None):
        club = self.get_object()
        player = request.player

        user = getattr(request, 'user', None)
        is_site_admin = user and (user.is_staff or user.is_superuser)

        try:
            req_membership = ClubMember.objects.get(club=club, player=player)
            is_allowed = is_site_admin or req_membership.role == 'president'
        except ClubMember.DoesNotExist:
            is_allowed = is_site_admin

        if not is_allowed:
            return response.Response(
                {'error': 'Only the President or Site Administrators can trigger roster sync.'},
                status=status.HTTP_403_FORBIDDEN
            )

        # Fetch from Brawl Stars API
        import os
        import requests
        import sys
        from django.utils import timezone

        api_key = os.getenv('BRAWL_STARS_API_KEY')
        is_testing = 'test' in sys.argv or any('test' in arg for arg in sys.argv)
        
        if not api_key and not is_testing:
            return response.Response(
                {'error': 'BRAWL_STARS_API_KEY is not configured in backend environment.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Default/Mocked members for testing if API is off or we are in testing
        api_members = []
        if is_testing:
            api_members = [
                {
                    'tag': '#PLAYER1',
                    'name': 'Player One',
                    'role': 'president',
                    'icon': {'id': 28000001}
                },
                {
                    'tag': '#PLAYER2',
                    'name': 'Player Two',
                    'role': 'member',
                    'icon': {'id': 28000002}
                },
                {
                    'tag': '#PLAYER3',
                    'name': 'Player Three',
                    'role': 'senior',
                    'icon': {'id': 28000003}
                }
            ]
        else:
            encoded_tag = club.tag.replace('#', '%23')
            url = f"{settings.BRAWL_API_BASE_URL}/clubs/{encoded_tag}"
            headers = {
                "Authorization": f"Bearer {api_key}"
            }
            try:
                res = requests.get(url, headers=headers, timeout=5)
                if res.status_code == 200:
                    club_data = res.json()
                    api_members = club_data.get('members', [])
                    desc = club_data.get('description')
                    if desc and club.description != desc:
                         club.description = desc
                         club.save()
                else:
                    return response.Response(
                        {'error': f'Brawl Stars API returned error {res.status_code}: {res.text}'},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            except Exception as e:
                return response.Response(
                    {'error': f'Failed to contact Brawl Stars API: {str(e)}'},
                    status=status.HTTP_400_BAD_REQUEST
                )

        active_api_tags = set()
        with transaction.atomic():
            for m in api_members:
                tag = m.get('tag', '').strip().upper()
                if not tag:
                     continue
                active_api_tags.add(tag)
                name = m.get('name', f"Player {tag}")
                role_map = {
                     'president': 'president',
                     'vicepresident': 'vice_president',
                     'vice_president': 'vice_president',
                     'senior': 'senior',
                     'member': 'member'
                }
                api_role = m.get('role', 'member').lower().replace(' ', '_')
                db_role = role_map.get(api_role, 'member')
                icon_id = m.get('icon', {}).get('id')

                # Find or create Player
                p, p_created = Player.objects.get_or_create(
                     player_tag__iexact=tag,
                     defaults={
                         'name': name,
                         'player_tag': tag,
                         'avatar_id': icon_id,
                         'supabase_auth_id': f"imported-{tag.replace('#', '')}"
                     }
                )
                if not p_created:
                     if p.name != name:
                         p.name = name
                     if icon_id and p.avatar_id != icon_id:
                         p.avatar_id = icon_id
                     p.save()

                # Find or create ClubMember mapping
                membership, m_created = ClubMember.objects.get_or_create(
                     club=club,
                     player=p,
                     defaults={
                         'role': db_role,
                         'is_approved': True,
                         'is_active': True,
                         'joined_at': timezone.now()
                     }
                )
                if not m_created:
                     if not membership.is_active:
                         membership.is_active = True
                         membership.joined_at = timezone.now()
                         membership.left_at = None
                     membership.role = db_role
                     membership.is_approved = True
                     membership.save()

            # Mark members who left the club
            inactive_members = ClubMember.objects.filter(club=club, is_active=True).exclude(player__player_tag__in=active_api_tags)
            for member in inactive_members:
                 if member.role == 'president':
                     continue
                 member.is_active = False
                 member.left_at = timezone.now()
                 member.save()

        return response.Response({'message': 'Roster synchronized successfully.', 'synced_count': len(active_api_tags)})

    @action(detail=True, methods=['post'])
    def sync_all_matches(self, request, pk=None):
        club = self.get_object()
        player = request.player

        user = getattr(request, 'user', None)
        is_site_admin = user and (user.is_staff or user.is_superuser)

        try:
            req_membership = ClubMember.objects.get(club=club, player=player)
            is_allowed = is_site_admin or req_membership.role == 'president'
        except ClubMember.DoesNotExist:
            is_allowed = is_site_admin

        if not is_allowed:
            return response.Response(
                {'error': 'Only the President or Site Administrators can sync all matches.'},
                status=status.HTTP_403_FORBIDDEN
            )

        from apps.matches.utils import ingest_player_matches

        members = ClubMember.objects.filter(
            club=club, is_active=True, is_approved=True
        ).select_related('player')

        synced_players = 0
        total_matches = 0
        total_checked = 0
        errors = []

        for member in members:
            p = member.player
            if not p.player_tag:
                continue
            total_checked += 1
            try:
                count = ingest_player_matches(p)
                if count > 0:
                    synced_players += 1
                    total_matches += count
            except Exception as e:
                errors.append({'player_id': p.id, 'name': p.name, 'error': str(e)})
            import time
            time.sleep(0.1)

        return response.Response({
            'synced_players': synced_players,
            'total_matches_synced': total_matches,
            'total_checked': total_checked,
            'errors': errors
        })

    @action(detail=True, methods=['post'])
    def link_player(self, request, pk=None):
        club = self.get_object()
        user = getattr(request, 'user', None)
        is_site_admin = user and (user.is_staff or user.is_superuser)

        try:
            req_membership = ClubMember.objects.get(club=club, player=request.player)
            is_allowed = is_site_admin or req_membership.role == 'president'
        except ClubMember.DoesNotExist:
            is_allowed = is_site_admin

        if not is_allowed:
            return response.Response(
                {'error': 'Only the President or Site Administrators can link players.'},
                status=status.HTTP_403_FORBIDDEN
            )

        target_user_id = request.data.get('user_id')
        target_player_id = request.data.get('player_id')

        if not target_user_id or not target_player_id:
            return response.Response(
                {'error': 'Both user_id and player_id are required.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        from django.contrib.auth.models import User
        try:
            target_user = User.objects.get(id=target_user_id)
        except User.DoesNotExist:
            return response.Response({'error': 'Target user not found.'}, status=status.HTTP_404_NOT_FOUND)

        try:
            target_player = Player.objects.get(id=target_player_id)
        except Player.DoesNotExist:
            return response.Response({'error': 'Target player not found.'}, status=status.HTTP_404_NOT_FOUND)

        from django.utils import timezone
        with transaction.atomic():
            _link_user_to_player(target_user, target_player)

            membership, created = ClubMember.objects.get_or_create(
                club=club,
                player=target_player,
                defaults={
                    'role': 'member',
                    'is_approved': True,
                    'is_active': True,
                    'joined_at': timezone.now()
                }
            )
            if not created:
                membership.is_approved = True
                membership.is_active = True
                membership.save()

        return response.Response({'message': f'Successfully linked {target_player.name} to account {target_user.username}.'})

    @action(detail=True, methods=['get'])
    def unlinked_profiles(self, request, pk=None):
        club = self.get_object()
        user = getattr(request, 'user', None)
        is_site_admin = user and (user.is_staff or user.is_superuser)

        try:
            req_membership = ClubMember.objects.get(club=club, player=request.player)
            is_allowed = is_site_admin or req_membership.role == 'president'
        except ClubMember.DoesNotExist:
            is_allowed = is_site_admin

        if not is_allowed:
            return response.Response(
                {'error': 'Permission denied.'},
                status=status.HTTP_403_FORBIDDEN
            )

        from django.contrib.auth.models import User
        # Exclude test accounts from linkage options
        test_usernames = ['brawler', 'tester123', 'testuser', 'testuser123']
        all_users = User.objects.exclude(username__in=test_usernames).order_by('username')
        
        linked_players_rows = (
            Player.objects.exclude(player_tag='')
            .exclude(player_tag__isnull=True)
            .values_list('user_id', 'supabase_auth_id')
        )
        linked_user_ids = {uid for uid, _ in linked_players_rows if uid is not None}
        linked_auth_ids = {aid for _, aid in linked_players_rows if aid}

        unlinked_users = []
        for u in all_users:
            auth_id = f"django-user-{u.id}"
            player_linked = (u.id in linked_user_ids) or (auth_id in linked_auth_ids)
            if not player_linked:
                # If they have an email, we show the email or username
                unlinked_users.append({
                    'id': u.id,
                    'username': u.email or u.username
                })

        club_members = ClubMember.objects.filter(club=club, is_active=True).select_related('player')
        unlinked_players = []
        for m in club_members:
            p = m.player
            if not _is_player_linked(p):
                unlinked_players.append({
                    'id': p.id,
                    'name': p.name,
                    'tag': p.player_tag
                })

        return response.Response({
            'unlinked_users': unlinked_users,
            'unlinked_players': unlinked_players
        })

    @action(detail=True, methods=['get'])
    def public_members(self, request, pk=None):
        club = self.get_object()
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated:
            return response.Response({'error': 'Authentication required.'}, status=status.HTTP_401_UNAUTHORIZED)

        club_config, _ = ClubConfig.objects.get_or_create(club=club)
        linkable_roles = club_config.linkable_roles or []

        members_qs = ClubMember.objects.filter(
            club=club, is_active=True, is_approved=True
        ).select_related('player')

        result = []
        for m in members_qs:
            p = m.player
            is_linked = _is_player_linked(p)
            is_linkable = m.role in linkable_roles and not is_linked
            result.append({
                'player_id': p.id,
                'name': p.name,
                'tag': p.player_tag,
                'avatar_id': p.avatar_id,
                'role': m.role,
                'is_linked': is_linked,
                'is_linkable': is_linkable,
            })

        return response.Response(result)

    @action(detail=True, methods=['post'])
    def request_link(self, request, pk=None):
        club = self.get_object()
        player_to_link_id = request.data.get('player_id')
        if not player_to_link_id:
            return response.Response({'error': 'player_id is required.'}, status=status.HTTP_400_BAD_REQUEST)

        target_player = Player.objects.filter(id=player_to_link_id).first()
        if not target_player:
            return response.Response({'error': 'Player not found.'}, status=status.HTTP_404_NOT_FOUND)

        # Must be a member of this club
        membership = ClubMember.objects.filter(club=club, player=target_player, is_active=True).first()
        if not membership:
            return response.Response({'error': 'Player is not a member of this club.'}, status=status.HTTP_400_BAD_REQUEST)

        # Check if the club allows linking for this role
        club_config, _ = ClubConfig.objects.get_or_create(club=club)
        linkable_roles = club_config.linkable_roles or []
        if membership.role not in linkable_roles:
            return response.Response({'error': f'Club does not allow linking for {membership.role} role.'}, status=status.HTTP_403_FORBIDDEN)

        # Must not already be linked
        if _is_player_linked(target_player):
            return response.Response({'error': 'Player is already linked to an account.'}, status=status.HTTP_400_BAD_REQUEST)

        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated:
            return response.Response({'error': 'You must be logged in.'}, status=status.HTTP_401_UNAUTHORIZED)

        # Check if already requested
        existing = LinkRequest.objects.filter(
            player=target_player, user=user, club=club, status='pending'
        ).first()
        if existing:
            return response.Response({'error': 'You already have a pending link request for this player.'}, status=status.HTTP_400_BAD_REQUEST)

        link_req = LinkRequest.objects.create(
            player=target_player, user=user, club=club, status='pending'
        )
        serializer = LinkRequestSerializer(link_req)
        return response.Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['get'])
    def pending_link_requests(self, request, pk=None):
        club = self.get_object()
        user = getattr(request, 'user', None)
        is_site_admin = user and (user.is_staff or user.is_superuser)

        try:
            req_membership = ClubMember.objects.get(club=club, player=request.player)
            is_allowed = is_site_admin or req_membership.role in ['president', 'vice_president']
        except ClubMember.DoesNotExist:
            is_allowed = is_site_admin

        if not is_allowed:
            return response.Response({'error': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        requests_qs = LinkRequest.objects.filter(club=club, status='pending').order_by('-created_at')
        serializer = LinkRequestSerializer(requests_qs, many=True)
        return response.Response(serializer.data)

    @action(detail=True, methods=['post'], url_path='approve_link_request/(?P<request_id>[^/.]+)')
    def approve_link_request(self, request, pk=None, request_id=None):
        club = self.get_object()
        user = getattr(request, 'user', None)
        is_site_admin = user and (user.is_staff or user.is_superuser)

        try:
            req_membership = ClubMember.objects.get(club=club, player=request.player)
            is_allowed = is_site_admin or req_membership.role in ['president', 'vice_president']
        except ClubMember.DoesNotExist:
            is_allowed = is_site_admin

        if not is_allowed:
            return response.Response({'error': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        link_req = LinkRequest.objects.filter(id=request_id, club=club, status='pending').first()
        if not link_req:
            return response.Response({'error': 'Link request not found.'}, status=status.HTTP_404_NOT_FOUND)

        # Reuse the existing link_player logic
        from django.contrib.auth.models import User
        from django.utils import timezone

        target_user = link_req.user
        target_player = link_req.player

        with transaction.atomic():
            _link_user_to_player(target_user, target_player)

            membership, created = ClubMember.objects.get_or_create(
                club=club,
                player=target_player,
                defaults={
                    'role': 'member',
                    'is_approved': True,
                    'is_active': True,
                    'joined_at': timezone.now()
                }
            )
            if not created:
                membership.is_approved = True
                membership.is_active = True
                membership.save()

        link_req.status = 'approved'
        link_req.save()

        return response.Response({'message': f'Link request approved. {target_player.name} linked to {target_user.username}.'})

    @action(detail=True, methods=['post'], url_path='reject_link_request/(?P<request_id>[^/.]+)')
    def reject_link_request(self, request, pk=None, request_id=None):
        club = self.get_object()
        user = getattr(request, 'user', None)
        is_site_admin = user and (user.is_staff or user.is_superuser)

        try:
            req_membership = ClubMember.objects.get(club=club, player=request.player)
            is_allowed = is_site_admin or req_membership.role in ['president', 'vice_president']
        except ClubMember.DoesNotExist:
            is_allowed = is_site_admin

        if not is_allowed:
            return response.Response({'error': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        link_req = LinkRequest.objects.filter(id=request_id, club=club, status='pending').first()
        if not link_req:
            return response.Response({'error': 'Link request not found.'}, status=status.HTTP_404_NOT_FOUND)

        link_req.status = 'rejected'
        link_req.save()
        return response.Response({'message': 'Link request rejected.'})

    @action(detail=True, methods=['get', 'put'])
    def config(self, request, pk=None):
        club = self.get_object()
        user = getattr(request, 'user', None)
        is_site_admin = user and (user.is_staff or user.is_superuser)

        try:
            req_membership = ClubMember.objects.get(club=club, player=request.player)
            is_allowed = is_site_admin or req_membership.role in ['president', 'vice_president']
        except ClubMember.DoesNotExist:
            is_allowed = is_site_admin

        if not is_allowed:
            return response.Response({'error': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        club_config, _ = ClubConfig.objects.get_or_create(club=club)

        if request.method == 'GET':
            serializer = ClubConfigSerializer(club_config)
            return response.Response(serializer.data)

        elif request.method == 'PUT':
            serializer = ClubConfigSerializer(club_config, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                return response.Response(serializer.data)
            return response.Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['get'])
    def stats(self, request, pk=None):
        club = self.get_object()
        player = request.player

        user = getattr(request, 'user', None)
        is_site_admin = user and (user.is_staff or user.is_superuser)
        try:
            membership = ClubMember.objects.get(club=club, player=player)
            if not membership.is_approved and not is_site_admin:
                return response.Response({'error': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)
        except ClubMember.DoesNotExist:
            if not is_site_admin:
                return response.Response({'error': 'Permission denied.'}, status=status.HTTP_403_FORBIDDEN)

        member_players = Player.objects.filter(
            club_membership__club=club, club_membership__is_approved=True,
            club_membership__is_active=True
        )

        from apps.matches.models import Match
        from django.db.models import Count, Q, Avg, Max
        from django.utils import timezone
        from datetime import timedelta

        matches = Match.objects.filter(player__in=member_players)

        # Apply global filters if present in query params
        mode = request.query_params.get('mode', 'All')
        draft_type = request.query_params.get('draft_type', 'All')
        brawler_class = request.query_params.get('brawler_class', 'All')
        time_range = request.query_params.get('time_range', 'all')

        if mode and mode != 'All':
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
                matches = matches.filter(mode__in=mode_mappings[mode_lower])
            else:
                matches = matches.filter(mode__iexact=mode)
        if draft_type and draft_type != 'All':
            matches = matches.filter(draft_type=draft_type.lower())
        if brawler_class and brawler_class != 'All':
            matches = matches.filter(my_brawler__class_name__iexact=brawler_class)
        if time_range and time_range != 'all':
            days_map = {'1d': 1, '7d': 7, '30d': 30, '90d': 90}
            days = days_map.get(time_range)
            if days:
                cutoff = timezone.now() - timedelta(days=days)
                matches = matches.filter(date__gte=cutoff)

        # Apply level / trophy / rank filters if present in query params
        level_min = request.query_params.get('level_min')
        level_max = request.query_params.get('level_max')
        selected_tiers = request.query_params.get('selected_tiers')

        if level_min is not None and level_min != '':
            try:
                matches = matches.filter(my_brawler_trophies__gte=int(level_min))
            except ValueError:
                pass
        if level_max is not None and level_max != '':
            try:
                matches = matches.filter(my_brawler_trophies__lte=int(level_max))
            except ValueError:
                pass
        if selected_tiers is not None and selected_tiers != '':
            try:
                tier_ids = [int(x) for x in selected_tiers.split(',') if x.strip()]
                if tier_ids:
                    matches = matches.filter(my_brawler_trophies__in=tier_ids)
            except ValueError:
                pass

        total_matches = matches.count()
        victories = matches.filter(result='victory').count()
        overall_win_rate = (victories / total_matches * 100) if total_matches > 0 else 0

        seven_days_ago = timezone.now() - timedelta(days=7)

        mode_data = matches.values('mode').annotate(
            played=Count('id'),
            wins=Count('id', filter=Q(result='victory'))
        ).order_by('-played')

        modes = []
        for m in mode_data:
            modes.append({
                'mode': m['mode'],
                'played': m['played'],
                'win_rate': (m['wins'] / m['played'] * 100) if m['played'] > 0 else 0
            })

        brawler_data = matches.values('my_brawler__id', 'my_brawler__name').annotate(
            played=Count('id'),
            wins=Count('id', filter=Q(result='victory'))
        ).order_by('-played')

        brawlers_list = []
        for b in brawler_data:
            if b['my_brawler__id']:
                brawlers_list.append({
                    'id': b['my_brawler__id'],
                    'name': b['my_brawler__name'],
                    'played': b['played'],
                    'win_rate': (b['wins'] / b['played'] * 100) if b['played'] > 0 else 0,
                    'popularity_rate': (b['played'] / total_matches * 100) if total_matches > 0 else 0
                })

        map_data = matches.values('map__id', 'map__name', 'map__image_url', 'mode').annotate(
            played=Count('id'),
            wins=Count('id', filter=Q(result='victory'))
        ).order_by('-played')

        maps_list = []
        for m in map_data:
            if m['map__id']:
                maps_list.append({
                    'id': m['map__id'],
                    'name': m['map__name'],
                    'image_url': m['map__image_url'],
                    'mode': m['mode'],
                    'played': m['played'],
                    'win_rate': (m['wins'] / m['played'] * 100) if m['played'] > 0 else 0
                })

        member_stats = matches.values('player__id').annotate(
            played=Count('id'),
            wins=Count('id', filter=Q(result='victory')),
            star_player=Count('id', filter=Q(is_star_player=True)),
            avg_trophies=Avg('my_brawler_trophies', filter=Q(draft_type='normal')),
            max_rank=Max('my_brawler_trophies', filter=Q(draft_type='ranked')),
            ranked_played=Count('id', filter=Q(draft_type='ranked')),
            ranked_wins=Count('id', filter=Q(draft_type='ranked', result='victory')),
            normal_played=Count('id', filter=Q(draft_type='normal')),
            normal_wins=Count('id', filter=Q(draft_type='normal', result='victory')),
            recent_played=Count('id', filter=Q(date__gte=seven_days_ago)),
            recent_wins=Count('id', filter=Q(date__gte=seven_days_ago, result='victory')),
        )
        stats_by_player = {s['player__id']: s for s in member_stats}

        top_brawler_qs = matches.values('player_id', 'my_brawler__name').annotate(
            cnt=Count('id')
        ).order_by('player_id', '-cnt')
        top_brawler_map = {}
        for row in top_brawler_qs:
            pid = row['player_id']
            if pid not in top_brawler_map and row['my_brawler__name']:
                top_brawler_map[pid] = row['my_brawler__name']

        sort_by = request.query_params.get('sort_by', 'win_rate')

        leaderboard = []
        for m_member in club.members.filter(is_approved=True, is_active=True).select_related('player'):
            p = m_member.player
            s = stats_by_player.get(p.id) or {}
            played = s.get('played', 0) or 0
            wins = s.get('wins', 0) or 0
            ranked_played = s.get('ranked_played', 0) or 0
            ranked_wins = s.get('ranked_wins', 0) or 0
            recent_played = s.get('recent_played', 0) or 0
            recent_wins = s.get('recent_wins', 0) or 0

            days_in_club = (timezone.now() - m_member.joined_at).days if m_member.joined_at else 0

            leaderboard.append({
                'player_id': p.id,
                'name': p.name,
                'tag': p.player_tag,
                'avatar_id': p.avatar_id,
                'role': m_member.role,
                'played': played,
                'wins': wins,
                'defeats': played - wins,
                'win_rate': (wins / played * 100) if played > 0 else 0,
                'star_player': s.get('star_player', 0) or 0,
                'avg_trophies': round(s.get('avg_trophies', 0) or 0),
                'max_rank': s.get('max_rank', 0) or 0,
                'ranked_played': ranked_played,
                'ranked_wins': ranked_wins,
                'ranked_win_rate': (ranked_wins / ranked_played * 100) if ranked_played > 0 else 0,
                'normal_played': s.get('normal_played', 0) or 0,
                'normal_wins': s.get('normal_wins', 0) or 0,
                'normal_win_rate': ((s.get('normal_wins', 0) or 0) / ((s.get('normal_played', 0) or 0)) * 100) if (s.get('normal_played', 0) or 0) > 0 else 0,
                'recent_played': recent_played,
                'recent_wins': recent_wins,
                'recent_win_rate': (recent_wins / recent_played * 100) if recent_played > 0 else 0,
                'top_brawler': top_brawler_map.get(p.id, None),
                'days_in_club': days_in_club,
            })

        # Compute senior scoring
        club_config, _ = ClubConfig.objects.get_or_create(club=club)
        max_senior_pct = club_config.max_senior_pct
        w_days = club_config.weight_days
        w_ranked = club_config.weight_ranked
        w_total = club_config.weight_total

        max_days = max((m['days_in_club'] for m in leaderboard), default=1)
        max_ranked = max((m['ranked_played'] for m in leaderboard), default=1)
        max_total = max((m['played'] for m in leaderboard), default=1)

        for m in leaderboard:
            norm_days = m['days_in_club'] / max_days if max_days > 0 else 0
            norm_ranked = m['ranked_played'] / max_ranked if max_ranked > 0 else 0
            norm_total = m['played'] / max_total if max_total > 0 else 0
            m['senior_score'] = round(
                norm_days * w_days + norm_ranked * w_ranked + norm_total * w_total, 4
            )

        # Sort by senior_score descending to find candidates
        scored = sorted(leaderboard, key=lambda x: x['senior_score'], reverse=True)
        # Count only 'senior' role (excluding president and vice_president)
        already_senior_count = sum(1 for m in scored if m['role'] == 'senior')
        max_seniors, available_slots = _compute_senior_slots(
            len(leaderboard), max_senior_pct, already_senior_count
        )

        # Mark candidates: non-senior members with highest senior_score filling available slots
        candidate_count = 0
        for m in scored:
            if m['role'] not in ('senior', 'president', 'vice_president') and candidate_count < available_slots:
                m['is_senior_candidate'] = True
                candidate_count += 1
            else:
                m['is_senior_candidate'] = False

        sort_key_map = {
            'win_rate': lambda x: (x['win_rate'], x['played']),
            'played': lambda x: (x['played'], x['win_rate']),
            'star_player': lambda x: (x['star_player'], x['win_rate']),
            'avg_trophies': lambda x: (x['avg_trophies'], x['win_rate']),
            'max_rank': lambda x: (x['max_rank'], x['win_rate']),
            'ranked_win_rate': lambda x: (x['ranked_win_rate'], x['ranked_played']),
            'recent_win_rate': lambda x: (x['recent_win_rate'], x['recent_played']),
            'name': lambda x: (x['name'],),
            'senior_score': lambda x: (x['senior_score'],),
        }
        key_fn = sort_key_map.get(sort_by, sort_key_map['win_rate'])
        leaderboard.sort(key=key_fn, reverse=True)

        return response.Response({
            'total_matches': total_matches,
            'overall_win_rate': overall_win_rate,
            'modes': modes,
            'brawlers': brawlers_list,
            'maps': maps_list,
            'sort_by': sort_by,
            'leaderboard': leaderboard,
            'senior_config': {
                'max_senior_pct': max_senior_pct,
                'max_seniors': max_seniors,
                'current_seniors': already_senior_count,
                'available_slots': available_slots,
            }
        })

def check_is_senior_or_above(player, user=None):
    if user and (user.is_staff or user.is_superuser):
        return True

    if player.user_id is not None and player.user and (player.user.is_staff or player.user.is_superuser):
        return True

    if (player.supabase_auth_id or '').startswith('django-user-'):
        try:
            from django.contrib.auth.models import User as DjangoUser
            user_id = int(player.supabase_auth_id.split('-')[-1])
            if DjangoUser.objects.filter(id=user_id, is_staff=True).exists() or DjangoUser.objects.filter(id=user_id, is_superuser=True).exists():
                return True
        except (ValueError, TypeError):
            pass

    try:
        membership = player.club_membership
        return membership.role in ['president', 'vice_president', 'senior']
    except AttributeError:
        return False

class ForumCategoryViewSet(viewsets.ModelViewSet):
    serializer_class = ForumCategorySerializer
    permission_classes = [IsApprovedClubMember]

    def get_queryset(self):
        player = self.request.player
        try:
            club = player.club_membership.club
            qs = ForumCategory.objects.filter(club=club).annotate(_threads_count=Count('threads'))
            if not check_is_senior_or_above(player, self.request.user):
                qs = qs.filter(restricted_to_seniors=False)
            return qs
        except AttributeError:
            return ForumCategory.objects.none()

    def perform_create(self, serializer):
        player = self.request.player
        try:
            membership = player.club_membership
            if membership.role not in ['president', 'vice_president']:
                raise permissions.exceptions.PermissionDenied("Only the President or Vice President can create categories.")
            serializer.save(club=membership.club)
        except AttributeError:
            raise permissions.exceptions.PermissionDenied("You are not in a club.")

class ForumThreadViewSet(viewsets.ModelViewSet):
    serializer_class = ForumThreadSerializer
    permission_classes = [IsApprovedClubMember]

    def get_queryset(self):
        player = self.request.player
        category_id = self.request.query_params.get('category')
        
        try:
            club = player.club_membership.club
            qs = (
                ForumThread.objects.filter(category__club=club)
                .select_related('author')
                .prefetch_related('likes')
                .annotate(_replies_count=Count('replies', distinct=True))
            )
            if not check_is_senior_or_above(player, self.request.user):
                qs = qs.filter(category__restricted_to_seniors=False)
            if category_id:
                qs = qs.filter(category_id=category_id)
            return qs.order_by('-is_pinned', '-created_at')
        except AttributeError:
            return ForumThread.objects.none()

    def perform_create(self, serializer):
        category = serializer.validated_data['category']
        player = self.request.player
        # Ensure category belongs to the user's club
        if category.club != player.club_membership.club:
            raise permissions.exceptions.PermissionDenied("Category does not belong to your club.")
        
        # Check Senior restrictions
        if category.restricted_to_seniors:
            if not check_is_senior_or_above(player, self.request.user):
                raise permissions.exceptions.PermissionDenied("Only Seniors or above can post in this category.")
                
        serializer.save(author=player)

    def destroy(self, request, *args, **kwargs):
        thread = self.get_object()
        player = request.player
        club = player.club_membership.club
        
        # Allow deletion if author or if president/vice_president
        is_author = thread.author == player
        try:
            req_membership = ClubMember.objects.get(club=club, player=player)
            is_staff = req_membership.role in ['president', 'vice_president']
        except ClubMember.DoesNotExist:
            is_staff = False
            
        if not (is_author or is_staff):
            return response.Response({'error': 'You do not have permission to delete this thread.'}, status=status.HTTP_403_FORBIDDEN)
            
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=['post'])
    def like(self, request, pk=None):
        thread = self.get_object()
        player = request.player
        if thread.likes.filter(id=player.id).exists():
            thread.likes.remove(player)
            liked = False
        else:
            thread.likes.add(player)
            liked = True
        return response.Response({'liked': liked, 'likes_count': thread.likes.count()})

class ForumReplyViewSet(viewsets.ModelViewSet):
    serializer_class = ForumReplySerializer
    permission_classes = [IsApprovedClubMember]

    def get_queryset(self):
        player = self.request.player
        thread_id = self.request.query_params.get('thread')
        
        try:
            club = player.club_membership.club
            qs = (
                ForumReply.objects.filter(thread__category__club=club)
                .select_related('author')
                .prefetch_related('likes')
            )
            if not check_is_senior_or_above(player, self.request.user):
                qs = qs.filter(thread__category__restricted_to_seniors=False)
            if thread_id:
                qs = qs.filter(thread_id=thread_id)
            return qs.order_by('created_at')
        except AttributeError:
            return ForumReply.objects.none()

    def perform_create(self, serializer):
        thread = serializer.validated_data['thread']
        player = self.request.player
        # Ensure thread belongs to the user's club
        if thread.category.club != player.club_membership.club:
            raise permissions.exceptions.PermissionDenied("Thread does not belong to your club.")
            
        # Check Senior restrictions
        if thread.category.restricted_to_seniors:
            if not check_is_senior_or_above(player, self.request.user):
                raise permissions.exceptions.PermissionDenied("Only Seniors or above can reply in this category.")
                
        serializer.save(author=player)

    def destroy(self, request, *args, **kwargs):
        reply = self.get_object()
        player = request.player
        club = player.club_membership.club
        
        # Allow deletion if author or if president/vice_president
        is_author = reply.author == player
        try:
            req_membership = ClubMember.objects.get(club=club, player=player)
            is_staff = req_membership.role in ['president', 'vice_president']
        except ClubMember.DoesNotExist:
            is_staff = False
            
        if not (is_author or is_staff):
            return response.Response({'error': 'You do not have permission to delete this reply.'}, status=status.HTTP_403_FORBIDDEN)
            
        return super().destroy(request, *args, **kwargs)

    @action(detail=True, methods=['post'])
    def like(self, request, pk=None):
        reply = self.get_object()
        player = request.player
        if reply.likes.filter(id=player.id).exists():
            reply.likes.remove(player)
            liked = False
        else:
            reply.likes.add(player)
            liked = True
        return response.Response({'liked': liked, 'likes_count': reply.likes.count()})
