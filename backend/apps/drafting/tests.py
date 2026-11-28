from django.test import TestCase, Client
from django.urls import reverse
from apps.core.models import Player, Brawler, Map
from apps.matches.models import Match, DraftEvent
from apps.drafting.models import Perception
from unittest.mock import patch

class DraftAssistantTests(TestCase):
    def setUp(self):
        # Create test Client
        self.client = Client()

        # Seed initial catalog items
        self.shelly = Brawler.objects.create(id="16000000", name="Shelly", class_name="Damage Dealer")
        self.colt = Brawler.objects.create(id="16000001", name="Colt", class_name="Damage Dealer")
        self.bull = Brawler.objects.create(id="16000002", name="Bull", class_name="Tank")
        
        self.stone_fort = Map.objects.create(id="15000001", name="Stone Fort", mode="Gem Grab", is_ranked=True)

        # Set HTTP Headers for Supabase Middleware Authentication
        self.auth_headers = {
            'HTTP_X_SUPABASE_USER_ID': 'supabase-test-uid-123',
            'HTTP_X_SUPABASE_USER_NAME': 'TestPlayer'
        }

    def test_supabase_auth_middleware(self):
        # Test request to me endpoint with headers
        response = self.client.get(reverse('player-me'), **self.auth_headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['name'], 'TestPlayer')
        self.assertEqual(response.json()['supabase_auth_id'], 'supabase-test-uid-123')

        # Verify Player object was created in database
        player_exists = Player.objects.filter(supabase_auth_id='supabase-test-uid-123').exists()
        self.assertTrue(player_exists)

    def test_post_match_and_draft_events(self):
        # Authenticate player first
        self.client.get(reverse('player-me'), **self.auth_headers)
        
        # Post match details
        payload = {
            "map_id": self.stone_fort.id,
            "my_brawler_id": self.shelly.id,
            "mode": "Gem Grab",
            "result": "victory",
            "draft_events": [
                {"type": "ban", "brawler_id": self.bull.id, "team": "enemy", "order": 1},
                {"type": "pick", "brawler_id": self.shelly.id, "team": "allied", "order": 2},
                {"type": "pick", "brawler_id": self.colt.id, "team": "enemy", "order": 3}
            ]
        }
        
        response = self.client.post(
            reverse('match-list'), 
            payload, 
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(response.status_code, 201)
        
        # Verify Match and Draft Events exist in DB
        self.assertEqual(Match.objects.count(), 1)
        self.assertEqual(DraftEvent.objects.count(), 3)
        
        match = Match.objects.first()
        self.assertEqual(match.my_brawler, self.shelly)
        self.assertEqual(match.result, "victory")

    def test_draft_suggestions(self):
        # Add some historical match to give Shelly a win and Colt a loss
        player = Player.objects.create(name="TestPlayer", supabase_auth_id="supabase-test-uid-123")
        
        # Shelly: 1 match, 1 victory
        m1 = Match.objects.create(player=player, map=self.stone_fort, my_brawler=self.shelly, mode="Gem Grab", result="victory")
        
        # Colt: 1 match, 0 victories (defeat)
        m2 = Match.objects.create(player=player, map=self.stone_fort, my_brawler=self.colt, mode="Gem Grab", result="defeat")

        # Set up draft request
        payload = {
            "map_id": self.stone_fort.id,
            "allies_picked": [],
            "enemies_picked": [self.bull.id],
            "allies_banned": [],
            "enemies_banned": []
        }

        response = self.client.post(
            reverse('draft-suggest'),
            payload,
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(response.status_code, 200)
        
        suggestions = response.json()['suggestions']
        self.assertTrue(len(suggestions) > 0)
        
        # Shelly should rank higher than Colt because of her 100% win rate vs Colt's 0%
        shelly_score = next(item for item in suggestions if item['brawler']['id'] == self.shelly.id)['score']
        colt_score = next(item for item in suggestions if item['brawler']['id'] == self.colt.id)['score']
        
        self.assertGreater(shelly_score, colt_score)

    def test_perception_upsert(self):
        # Authenticate
        self.client.get(reverse('player-me'), **self.auth_headers)
        player = Player.objects.get(supabase_auth_id='supabase-test-uid-123')
        
        # Create a match
        match = Match.objects.create(player=player, map=self.stone_fort, my_brawler=self.shelly, mode="Gem Grab", result="victory")

        payload = {
            "match_id": match.id,
            "my_brawler_id": self.shelly.id,
            "brawler_rival_id": self.bull.id,
            "value": -2  # Counter
        }

        # Create perception
        response = self.client.post(
            reverse('perception-list'),
            payload,
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Perception.objects.count(), 1)
        self.assertEqual(Perception.objects.first().value, -2)

        # Update perception
        payload["value"] = 1  # Easy
        response = self.client.post(
            reverse('perception-list'),
            payload,
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Perception.objects.count(), 1)
        self.assertEqual(Perception.objects.first().value, 1)

    def test_draft_suggestions_with_mode_filtered_perceptions(self):
        # Authenticate
        self.client.get(reverse('player-me'), **self.auth_headers)
        player = Player.objects.get(supabase_auth_id='supabase-test-uid-123')

        # Create two maps: Gem Grab (same mode as draft) and Brawl Ball (different mode)
        gem_grab_map = self.stone_fort  # Gem Grab
        brawl_ball_map = Map.objects.create(id="15000002", name="Sneaky Fields", mode="Brawl Ball", is_ranked=True)

        # Create matches
        m_gem_grab = Match.objects.create(player=player, map=gem_grab_map, my_brawler=self.shelly, mode="Gem Grab", result="victory")
        m_brawl_ball = Match.objects.create(player=player, map=brawl_ball_map, my_brawler=self.shelly, mode="Brawl Ball", result="victory")

        # Create perceptions for Shelly vs Colt
        # 1. Gem Grab perception: Shelly vs Colt is Easy (1)
        Perception.objects.create(match=m_gem_grab, player=player, my_brawler=self.shelly, brawler_rival=self.colt, value=1)
        # 2. Brawl Ball perception: Shelly vs Colt is Counter (-2)
        Perception.objects.create(match=m_brawl_ball, player=player, my_brawler=self.shelly, brawler_rival=self.colt, value=-2)

        # Suggest for Gem Grab map -> Should filter and only use Gem Grab perception (value=1 -> factor=1.15)
        payload = {
            "map_id": gem_grab_map.id,
            "allies_picked": [],
            "enemies_picked": [self.colt.id],
            "allies_banned": [],
            "enemies_banned": []
        }
        response = self.client.post(
            reverse('draft-suggest'),
            payload,
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(response.status_code, 200)
        suggestions = response.json()['suggestions']
        shelly_score_gem_grab = next(item for item in suggestions if item['brawler']['id'] == self.shelly.id)['score']

        # Suggest for a different map (e.g. Brawl Ball map) -> Should filter and use Brawl Ball perception (value=-2 -> factor=0.65)
        payload["map_id"] = brawl_ball_map.id
        response = self.client.post(
            reverse('draft-suggest'),
            payload,
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(response.status_code, 200)
        suggestions2 = response.json()['suggestions']
        shelly_score_brawl_ball = next(item for item in suggestions2 if item['brawler']['id'] == self.shelly.id)['score']

        # Shelly should have a significantly higher score in Gem Grab than Brawl Ball due to perception filtering
        self.assertGreater(shelly_score_gem_grab, shelly_score_brawl_ball)

    @patch('requests.get')
    def test_link_api_match(self, mock_get):
        from django.contrib.auth.models import User
        from rest_framework.authtoken.models import Token

        # Setup mock BS API response for battle log
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {
            'items': [
                {
                    'battleTime': '20260613T211812.000Z',
                    'event': {'map': 'Whisper Vale'},
                    'battle': {
                        'result': 'victory',
                        'teams': [
                            [
                                {
                                    'tag': '#TESTTAG123',
                                    'brawler': {'id': 16000000, 'name': 'LEON'}
                                }
                            ],
                            []
                        ]
                    }
                }
            ]
        }

        # Create player, brawler, map, and a manual unlinked match
        player = Player.objects.create(name="Walter Test", player_tag="#TESTTAG123", supabase_auth_id="django-user-999")
        user = User.objects.create(username="user_999")
        player.supabase_auth_id = f"django-user-{user.id}"
        player.save()

        brawler = Brawler.objects.create(id="16000022", name="LEON")
        map_obj = Map.objects.create(id="99", name="Whisper Vale", mode="gemGrab")
        match = Match.objects.create(
            player=player,
            map=map_obj,
            my_brawler=brawler,
            mode="gemGrab",
            result="victory",
            draft_type="ranked"
        )

        token = Token.objects.create(user=user)
        self.client.defaults['HTTP_AUTHORIZATION'] = f'Token {token.key}'

        # Call link-api endpoint
        url = reverse('match-detail', kwargs={'pk': match.id}) + 'link-api/'
        response = self.client.post(url)
        
        self.assertEqual(response.status_code, 200)
        match.refresh_from_db()
        self.assertEqual(match.api_match_id, '20260613T211812.000Z')

    def test_perception_neutral_value_is_deleted_or_not_saved(self):
        from django.contrib.auth.models import User
        from rest_framework.authtoken.models import Token

        # Create player, brawler, map, match
        player = Player.objects.create(name="Walter Test", player_tag="#TESTTAG123", supabase_auth_id="django-user-999")
        user = User.objects.create(username="user_999")
        player.supabase_auth_id = f"django-user-{user.id}"
        player.save()

        brawler = self.shelly
        rival = self.colt
        map_obj = Map.objects.create(id="99", name="Whisper Vale", mode="gemGrab")
        match = Match.objects.create(
            player=player,
            map=map_obj,
            my_brawler=brawler,
            mode="gemGrab",
            result="victory",
            draft_type="ranked"
        )

        token = Token.objects.create(user=user)
        self.client.defaults['HTTP_AUTHORIZATION'] = f'Token {token.key}'

        # Create an initial easy perception
        Perception.objects.create(
            match=match,
            player=player,
            my_brawler=brawler,
            brawler_rival=rival,
            value=1
        )
        self.assertEqual(Perception.objects.filter(match=match, brawler_rival=rival).count(), 1)

        # Send a POST payload with value=0 (neutral) to update it
        url = reverse('perception-list')
        payload = {
            "match_id": match.id,
            "brawler_rival_id": rival.id,
            "value": 0
        }
        response = self.client.post(url, payload, content_type='application/json')
        self.assertEqual(response.status_code, 201)

        # Verify the perception record has been DELETED from the database
        self.assertEqual(Perception.objects.filter(match=match, brawler_rival=rival).count(), 0)

    @patch('requests.get')
    def test_sync_api_matches(self, mock_get):
        from django.contrib.auth.models import User
        from rest_framework.authtoken.models import Token

        # Create player, user
        player = Player.objects.create(name="Walter Test", player_tag="#TESTTAG123", supabase_auth_id="django-user-999")
        user = User.objects.create(username="user_999")
        player.supabase_auth_id = f"django-user-{user.id}"
        player.save()

        # Setup mock BS API response for battle log (valid 3v3 team battle: 2 teams, 3 players each)
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {
            'items': [
                {
                    'battleTime': '20260613T211812.000Z',
                    'event': {'map': 'Whisper Vale'},
                    'battle': {
                        'result': 'victory',
                        'teams': [
                            [
                                {'tag': '#TESTTAG123', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}},
                                {'tag': '#ALLY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ALLY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ],
                            [
                                {'tag': '#ENEMY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY3', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ]
                        ]
                    }
                }
            ]
        }

        # Create map in catalog
        map_obj = Map.objects.create(id="99", name="Whisper Vale", mode="gemGrab", is_ranked=True)

        token = Token.objects.create(user=user)
        self.client.defaults['HTTP_AUTHORIZATION'] = f'Token {token.key}'

        # Call sync-api endpoint
        url = reverse('match-list') + 'sync-api/'
        response = self.client.post(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['synced_count'], 1)

        # Verify a new Match and DraftEvents were created in the DB
        match = Match.objects.get(player=player, api_match_id='20260613T211812.000Z')
        self.assertEqual(match.map, map_obj)
        self.assertEqual(match.my_brawler, self.shelly)
        self.assertEqual(match.draft_events.count(), 6)

    @patch('requests.get')
    def test_sync_api_trophy_filtering(self, mock_get):
        from django.contrib.auth.models import User
        from rest_framework.authtoken.models import Token

        # Set player to ignore normal matches under 800 trophies
        player = Player.objects.create(
            name="Trophy Test Player", 
            player_tag="#TROPHYTAG", 
            supabase_auth_id="django-user-888",
            min_normal_trophies=800
        )
        user = User.objects.create(username="user_888")
        player.supabase_auth_id = f"django-user-{user.id}"
        player.save()

        # Mock two normal battles from API:
        # Match A: Shelly, 500 trophies (should be skipped since 500 < 800 and no prior ranked match)
        # Match B: Colt, 900 trophies (should be imported since 900 >= 800)
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {
            'items': [
                {
                    'battleTime': '20260613T211812.000Z',
                    'event': {'map': 'Whisper Vale'},
                    'battle': {
                        'result': 'victory',
                        'teams': [
                            [
                                {'tag': '#TROPHYTAG', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY', 'trophies': 500}},
                                {'tag': '#ALLY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ALLY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ],
                            [
                                {'tag': '#ENEMY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY3', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ]
                        ]
                    }
                },
                {
                    'battleTime': '20260613T221812.000Z',
                    'event': {'map': 'Whisper Vale'},
                    'battle': {
                        'result': 'victory',
                        'teams': [
                            [
                                {'tag': '#TROPHYTAG', 'brawler': {'id': self.colt.id, 'name': 'COLT', 'trophies': 900}},
                                {'tag': '#ALLY1', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}},
                                {'tag': '#ALLY2', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}}
                            ],
                            [
                                {'tag': '#ENEMY1', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}},
                                {'tag': '#ENEMY2', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}},
                                {'tag': '#ENEMY3', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}}
                            ]
                        ]
                    }
                }
            ]
        }

        # Create normal/unranked map in catalog
        map_obj = Map.objects.create(id="88", name="Whisper Vale", mode="gemGrab", is_ranked=False)

        token = Token.objects.create(user=user)
        self.client.defaults['HTTP_AUTHORIZATION'] = f'Token {token.key}'

        # Call sync-api endpoint
        url = reverse('match-list') + 'sync-api/'
        response = self.client.post(url)
        self.assertEqual(response.status_code, 200)
        # Both matches should be synced
        self.assertEqual(response.json()['synced_count'], 2)

        self.assertTrue(Match.objects.filter(player=player, my_brawler=self.colt).exists())
        self.assertTrue(Match.objects.filter(player=player, my_brawler=self.shelly).exists())

    def test_draft_suggestions_trophy_filtering(self):
        # Authenticate player
        self.client.get(reverse('player-me'), **self.auth_headers)
        player = Player.objects.get(supabase_auth_id='supabase-test-uid-123')

        # Create normal matches with different trophies
        Match.objects.create(player=player, map=self.stone_fort, my_brawler=self.shelly, result='victory', draft_type='normal', my_brawler_trophies=1200)
        Match.objects.create(player=player, map=self.stone_fort, my_brawler=self.colt, result='victory', draft_type='normal', my_brawler_trophies=500)

        # Call DraftSuggestionView with min_trophies = 1000
        url = reverse('draft-suggest')
        data = {
            'map_id': self.stone_fort.id,
            'allies_picked': [],
            'enemies_picked': [],
            'allies_banned': [],
            'enemies_banned': [],
            'draft_type': 'normal',
            'min_trophies': 1000
        }
        response = self.client.post(url, data, format='json', **self.auth_headers)
        self.assertEqual(response.status_code, 200)

        suggestions = response.json()['suggestions']
        # Shelly should have higher score since her 1200 trophy match is counted, while Colt's 500 trophy match is filtered out
        shelly_sug = next(s for s in suggestions if s['brawler']['id'] == self.shelly.id)
        colt_sug = next(s for s in suggestions if s['brawler']['id'] == self.colt.id)
        self.assertGreater(shelly_sug['score'], colt_sug['score'])

    @patch('requests.get')
    def test_sync_api_mode_filtering(self, mock_get):
        from django.contrib.auth.models import User
        from rest_framework.authtoken.models import Token

        # Create player, user
        player = Player.objects.create(name="Mode Test Player", player_tag="#MODETAG", supabase_auth_id="django-user-777")
        user = User.objects.create(username="user_777")
        player.supabase_auth_id = f"django-user-{user.id}"
        player.save()

        # Setup mock BS API response: 1 Gem Grab match (should sync) and 1 Basket Brawl match (should be skipped)
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {
            'items': [
                {
                    'battleTime': '20260613T211812.000Z',
                    'event': {'map': 'Whisper Vale'},
                    'battle': {
                        'result': 'victory',
                        'teams': [
                            [
                                {'tag': '#MODETAG', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY', 'trophies': 900}},
                                {'tag': '#ALLY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ALLY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ],
                            [
                                {'tag': '#ENEMY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY3', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ]
                        ]
                    }
                },
                {
                    'battleTime': '20260613T221812.000Z',
                    'event': {'map': 'Ball Hog'},
                    'battle': {
                        'result': 'victory',
                        'teams': [
                            [
                                {'tag': '#MODETAG', 'brawler': {'id': self.colt.id, 'name': 'COLT', 'trophies': 900}},
                                {'tag': '#ALLY1', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}},
                                {'tag': '#ALLY2', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}}
                            ],
                            [
                                {'tag': '#ENEMY1', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}},
                                {'tag': '#ENEMY2', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}},
                                {'tag': '#ENEMY3', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}}
                            ]
                        ]
                    }
                }
            ]
        }

        # Create maps in catalog
        map_gem = Map.objects.create(id="99", name="Whisper Vale", mode="gemGrab", is_ranked=True)
        map_basket = Map.objects.create(id="101", name="Ball Hog", mode="Basket Brawl", is_ranked=False)

        token = Token.objects.create(user=user)
        self.client.defaults['HTTP_AUTHORIZATION'] = f'Token {token.key}'

        # Call sync-api endpoint
        url = reverse('match-list') + 'sync-api/'
        response = self.client.post(url)
        self.assertEqual(response.status_code, 200)
        # Only the Gem Grab match should be synced
        self.assertEqual(response.json()['synced_count'], 1)

        self.assertTrue(Match.objects.filter(player=player, map=map_gem).exists())
        self.assertFalse(Match.objects.filter(player=player, map=map_basket).exists())

    @patch('requests.get')
    def test_sync_api_draft_type_resolution(self, mock_get):
        from django.contrib.auth.models import User
        from rest_framework.authtoken.models import Token

        # Set player to ignore normal matches under 750 trophies
        player = Player.objects.create(
            name="Draft Type Player", 
            player_tag="#DRAFTTAG", 
            supabase_auth_id="django-user-666",
            min_normal_trophies=750
        )
        user = User.objects.create(username="user_666")
        player.supabase_auth_id = f"django-user-{user.id}"
        player.save()

        # Mock two battles:
        # Match A: played on a map that is ranked, but type="ranked" (trophy match) and brawler has 500 trophies (should be filtered out because it is normal)
        # Match B: played on the same map, type="soloRanked" (ranked mode match) and brawler has 500 trophies (should be imported because it is ranked mode)
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {
            'items': [
                {
                    'battleTime': '20260613T211812.000Z',
                    'event': {'map': 'Whisper Vale'},
                    'battle': {
                        'type': 'ranked', # Normal trophy match
                        'result': 'victory',
                        'teams': [
                            [
                                {'tag': '#DRAFTTAG', 'brawler': {'id': self.colt.id, 'name': 'COLT', 'trophies': 500}},
                                {'tag': '#ALLY1', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}},
                                {'tag': '#ALLY2', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}}
                            ],
                            [
                                {'tag': '#ENEMY1', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}},
                                {'tag': '#ENEMY2', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}},
                                {'tag': '#ENEMY3', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY'}}
                            ]
                        ]
                    }
                },
                {
                    'battleTime': '20260613T221812.000Z',
                    'event': {'map': 'Whisper Vale'},
                    'battle': {
                        'type': 'soloRanked', # Ranked match
                        'result': 'victory',
                        'teams': [
                            [
                                {'tag': '#DRAFTTAG', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY', 'trophies': 500}},
                                {'tag': '#ALLY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ALLY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ],
                            [
                                {'tag': '#ENEMY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY3', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ]
                        ]
                    }
                }
            ]
        }

        # Create map in catalog (marked as is_ranked=True)
        map_obj = Map.objects.create(id="99", name="Whisper Vale", mode="gemGrab", is_ranked=True)

        token = Token.objects.create(user=user)
        self.client.defaults['HTTP_AUTHORIZATION'] = f'Token {token.key}'

        # Call sync-api endpoint
        url = reverse('match-list') + 'sync-api/'
        response = self.client.post(url)
        self.assertEqual(response.status_code, 200)
        
        # Both matches should be synced
        self.assertEqual(response.json()['synced_count'], 2)

        # Verify the matches in the database
        self.assertEqual(Match.objects.filter(player=player).count(), 2)
        match_a = Match.objects.get(player=player, api_match_id='20260613T211812.000Z')
        self.assertEqual(match_a.draft_type, 'normal')
        match_b = Match.objects.get(player=player, api_match_id='20260613T221812.000Z')
        self.assertEqual(match_b.draft_type, 'ranked')

    @patch('requests.get')
    def test_last_battle_ingest_filters(self, mock_get):
        from django.contrib.auth.models import User
        from rest_framework.authtoken.models import Token

        # Set player to ignore normal matches under 750 trophies
        player = Player.objects.create(
            name="Ingest Filter Player", 
            player_tag="#INGESTTAG", 
            supabase_auth_id="django-user-555",
            min_normal_trophies=750
        )
        user = User.objects.create(username="user_555")
        player.supabase_auth_id = f"django-user-{user.id}"
        player.save()

        # Mock two battles in player's history:
        # 1. Match A (most recent, index 0): normal match with 500 trophies (should be skipped because of the 750 trophies filter)
        # 2. Match B (older, index 1): normal match with 800 trophies (should be selected because it passes the filter)
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {
            'items': [
                {
                    'battleTime': '20260614T010000.000Z',
                    'event': {'map': 'Whisper Vale'},
                    'battle': {
                        'type': 'ranked', # Normal match
                        'result': 'victory',
                        'teams': [
                            [
                                {'tag': '#INGESTTAG', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY', 'trophies': 500}},
                                {'tag': '#ALLY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ALLY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ],
                            [
                                {'tag': '#ENEMY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY3', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ]
                        ]
                    }
                },
                {
                    'battleTime': '20260614T005000.000Z',
                    'event': {'map': 'Whisper Vale'},
                    'battle': {
                        'type': 'ranked', # Normal match
                        'result': 'defeat',
                        'teams': [
                            [
                                {'tag': '#INGESTTAG', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY', 'trophies': 800}},
                                {'tag': '#ALLY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ALLY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ],
                            [
                                {'tag': '#ENEMY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY3', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ]
                        ]
                    }
                }
            ]
        }

        # Create map in catalog
        map_obj = Map.objects.create(id="99", name="Whisper Vale", mode="gemGrab", is_ranked=True)

        token = Token.objects.create(user=user)
        self.client.defaults['HTTP_AUTHORIZATION'] = f'Token {token.key}'

        # Call the last-battle endpoint
        url = reverse('last-battle-ingest')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        
        # Verify it picked Match A (battleTime '20260614T010000.000Z', result 'victory')
        self.assertEqual(response.json()['api_match_id'], '20260614T010000.000Z')
        self.assertEqual(response.json()['result'], 'victory')

        # Now, create both matches in the database to simulate that they are already recorded
        Match.objects.create(
            player=player,
            map=map_obj,
            my_brawler=self.shelly,
            result='victory',
            api_match_id='20260614T010000.000Z',
            draft_type='normal',
            my_brawler_trophies=500
        )
        Match.objects.create(
            player=player,
            map=map_obj,
            my_brawler=self.shelly,
            result='defeat',
            api_match_id='20260614T005000.000Z',
            draft_type='normal',
            my_brawler_trophies=800
        )

        # Call last-battle again. It should fail with a 400 Bad Request because the match is already recorded.
        response2 = self.client.get(url)
        self.assertEqual(response2.status_code, 400)
        self.assertIn("already recorded", response2.json()['error'])

    def test_matchup_and_synergy_refinements(self):
        from apps.brawlers.models import MetaMatchup
        
        # Authenticate first to ensure the player exists
        self.client.get(reverse('player-me'), **self.auth_headers)
        player = Player.objects.get(supabase_auth_id='supabase-test-uid-123')

        # 1. Test Synergy Factor threshold and averaging:
        # Create matches where player plays Shelly and Colt is an ally.
        # We will test two scenarios:
        # A) 4 games (below threshold of 5) -> should result in synergy factor 1.0
        # B) 5 games (reaches threshold) -> should calculate synergy factor based on games

        # Colt as ally (all victories)
        for i in range(4):
            m = Match.objects.create(
                player=player, map=self.stone_fort, my_brawler=self.shelly, mode="Gem Grab", result="victory"
            )
            DraftEvent.objects.create(match=m, brawler=self.colt, team="allied", type="pick", order=3)

        # Let's request suggestions with Colt as ally.
        # Since games_count (4) < 5, Colt synergy factor should be 1.0.
        payload_colt_4 = {
            "map_id": self.stone_fort.id,
            "allies_picked": [self.colt.id],
            "enemies_picked": [],
            "allies_banned": [],
            "enemies_banned": []
        }
        res = self.client.post(
            reverse('draft-suggest'),
            payload_colt_4,
            content_type='application/json',
            **self.auth_headers
        )
        self.assertEqual(res.status_code, 200)
        suggestions = res.json()['suggestions']
        shelly_sug = next(s for s in suggestions if s['brawler']['id'] == self.shelly.id)
        # Component C synergy factor should be 1.0
        self.assertEqual(shelly_sug['components']['C_synergy_factor'], 1.0)

        # Now add a 5th game to reach the threshold
        m5 = Match.objects.create(
            player=player, map=self.stone_fort, my_brawler=self.shelly, mode="Gem Grab", result="victory"
        )
        DraftEvent.objects.create(match=m5, brawler=self.colt, team="allied", type="pick", order=3)

        # Calculate expected factor: 5 wins, 5 games.
        # syn_rate = (5 + 2.5) / (5 + 5) = 7.5 / 10 = 0.75
        # Colt factor = 0.75 / 0.5 = 1.50
        res2 = self.client.post(
            reverse('draft-suggest'),
            payload_colt_4,
            content_type='application/json',
            **self.auth_headers
        )
        shelly_sug2 = next(s for s in res2.json()['suggestions'] if s['brawler']['id'] == self.shelly.id)
        self.assertEqual(shelly_sug2['components']['C_synergy_factor'], 1.5)

        # Test Averaging instead of multiplying:
        # Add another ally pick (Bull) who has 0 synergy games with Shelly (factor 1.0).
        # Average factor should be (1.5 + 1.0) / 2 = 1.25. (If it multiplied, it would be 1.5 * 1.0 = 1.5).
        payload_two_allies = {
            "map_id": self.stone_fort.id,
            "allies_picked": [self.colt.id, self.bull.id],
            "enemies_picked": [],
            "allies_banned": [],
            "enemies_banned": []
        }
        res3 = self.client.post(
            reverse('draft-suggest'),
            payload_two_allies,
            content_type='application/json',
            **self.auth_headers
        )
        shelly_sug3 = next(s for s in res3.json()['suggestions'] if s['brawler']['id'] == self.shelly.id)
        self.assertEqual(shelly_sug3['components']['C_synergy_factor'], 1.25)

        # 2. Test Matchup Factor Fallback (Component B):
        # Create matches where player plays Shelly and Bull is enemy.
        # We will NOT record any perceptions.
        # Create 5 matches (3 victories, 2 defeats) against Bull.
        for i in range(5):
            res_str = "victory" if i < 3 else "defeat"
            m = Match.objects.create(
                player=player, map=self.stone_fort, my_brawler=self.shelly, mode="Gem Grab", result=res_str
            )
            DraftEvent.objects.create(match=m, brawler=self.bull, team="enemy", type="pick", order=4)

        # Set up a MetaMatchup win rate for Shelly vs Bull: 0.60
        MetaMatchup.objects.create(brawler_a=self.shelly, brawler_b=self.bull, win_rate_a=0.60)

        # Without perceptions recorded, the matchup factor should use the Bayesian smoothed win rate against enemy:
        # wins = 3, games = 5, meta_matchup_wr = 0.60, k_prior = 5.0
        # alpha_prior = 0.60 * 5.0 = 3.0
        # smoothed_match_wr = (3 + 3.0) / (5 + 5.0) = 6.0 / 10.0 = 0.60
        # Factor = 0.60 / 0.5 = 1.20
        payload_matchup = {
            "map_id": self.stone_fort.id,
            "allies_picked": [],
            "enemies_picked": [self.bull.id],
            "allies_banned": [],
            "enemies_banned": []
        }
        res4 = self.client.post(
            reverse('draft-suggest'),
            payload_matchup,
            content_type='application/json',
            **self.auth_headers
        )
        shelly_sug4 = next(s for s in res4.json()['suggestions'] if s['brawler']['id'] == self.shelly.id)
        self.assertEqual(shelly_sug4['components']['B_matchup_factor'], 1.20)

    @patch('requests.get')
    def test_link_draft_ranked_sets(self, mock_get):
        from django.contrib.auth.models import User
        from rest_framework.authtoken.models import Token

        # Set up player, user
        player = Player.objects.create(name="Sets Link Player", player_tag="#SETSTAG", supabase_auth_id="django-user-1234")
        user = User.objects.create(username="user_1234")
        player.supabase_auth_id = f"django-user-{user.id}"
        player.save()

        # Mock two sets of a ranked match with same composition, map, and times within 10 minutes
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {
            'items': [
                {
                    'battleTime': '20260614T170200.000Z',
                    'event': {'map': 'Stone Fort'},
                    'battle': {
                        'type': 'soloRanked',
                        'result': 'victory',
                        'teams': [
                            [
                                {'tag': '#SETSTAG', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY', 'trophies': 900}},
                                {'tag': '#ALLY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ALLY2', 'brawler': {'id': self.bull.id, 'name': 'BULL'}}
                            ],
                            [
                                {'tag': '#ENEMY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY3', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ]
                        ]
                    }
                },
                {
                    'battleTime': '20260614T170000.000Z',
                    'event': {'map': 'Stone Fort'},
                    'battle': {
                        'type': 'soloRanked',
                        'result': 'defeat',
                        'teams': [
                            [
                                {'tag': '#SETSTAG', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY', 'trophies': 900}},
                                {'tag': '#ALLY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ALLY2', 'brawler': {'id': self.bull.id, 'name': 'BULL'}}
                            ],
                            [
                                {'tag': '#ENEMY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY3', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ]
                        ]
                    }
                }
            ]
        }

        token = Token.objects.create(user=user)
        self.client.defaults['HTTP_AUTHORIZATION'] = f'Token {token.key}'

        # Link draft payload
        payload = {
            "map_id": self.stone_fort.id,
            "my_brawler_id": self.shelly.id,
            "allies_picked": [self.colt.id, self.bull.id],
            "enemies_picked": [self.colt.id, self.colt.id, self.colt.id]
        }

        response = self.client.post(reverse('draft-link'), payload, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['draft_type'], 'ranked')
        self.assertEqual(len(data['sets']), 2)
        self.assertEqual(data['sets'][0]['api_match_id'], '20260614T170000.000Z')
        self.assertEqual(data['sets'][0]['result'], 'defeat')
        self.assertEqual(data['sets'][1]['api_match_id'], '20260614T170200.000Z')
        self.assertEqual(data['sets'][1]['result'], 'victory')

    def test_submit_match_series(self):
        from django.contrib.auth.models import User
        from rest_framework.authtoken.models import Token
        from apps.matches.models import Match, DraftEvent
        from apps.drafting.models import Perception

        # Set up player, user
        player = Player.objects.create(name="Series Submit Player", player_tag="#SERIESTAG", supabase_auth_id="django-user-5678")
        user = User.objects.create(username="user_5678")
        player.supabase_auth_id = f"django-user-{user.id}"
        player.save()

        token = Token.objects.create(user=user)
        self.client.defaults['HTTP_AUTHORIZATION'] = f'Token {token.key}'

        # Submit match series payload
        payload = {
            "map_id": self.stone_fort.id,
            "my_brawler_id": self.shelly.id,
            "mode": "Gem Grab",
            "draft_type": "ranked",
            "draft_events": [
                {"type": "pick", "brawler_id": self.shelly.id, "team": "allied", "order": 1},
                {"type": "pick", "brawler_id": self.colt.id, "team": "enemy", "order": 2}
            ],
            "perceptions": [
                {"brawler_rival_id": self.colt.id, "value": -1}
            ],
            "sets": [
                {"api_match_id": "20260614T170000.000Z", "result": "defeat", "my_brawler_trophies": 900, "is_star_player": False},
                {"api_match_id": "20260614T170200.000Z", "result": "victory", "my_brawler_trophies": 900, "is_star_player": True}
            ]
        }

        # POST to submit-series endpoint (action on MatchViewSet, router resolves to match-submit-series)
        url = reverse('match-list') + 'submit-series/'
        response = self.client.post(url, payload, content_type='application/json')
        self.assertEqual(response.status_code, 201)

        # Verify matches created
        matches = Match.objects.filter(player=player).order_by('api_match_id')
        self.assertEqual(matches.count(), 2)
        
        # Both matches must share the same series_api_match_id (first set's API ID)
        self.assertEqual(matches[0].series_api_match_id, "20260614T170000.000Z")
        self.assertEqual(matches[1].series_api_match_id, "20260614T170000.000Z")
        self.assertEqual(matches[0].result, "defeat")
        self.assertEqual(matches[1].result, "victory")

        # DraftEvents should now be logged on BOTH matches
        self.assertEqual(DraftEvent.objects.filter(match=matches[0]).count(), 2)
        self.assertEqual(DraftEvent.objects.filter(match=matches[1]).count(), 2)

        self.assertEqual(Perception.objects.filter(match=matches[0]).count(), 1)
        self.assertEqual(Perception.objects.filter(match=matches[1]).count(), 0)

    @patch('requests.get')
    def test_link_api_ranked_sets(self, mock_get):
        from django.contrib.auth.models import User
        from rest_framework.authtoken.models import Token
        from apps.matches.models import Match, DraftEvent

        # Set up player, user
        player = Player.objects.create(name="API Link Player", player_tag="#SETSTAG", supabase_auth_id="django-user-987")
        user = User.objects.create(username="user_987")
        player.supabase_auth_id = f"django-user-{user.id}"
        player.save()

        # Mock two sets of a ranked match with same composition, map, and times within 10 minutes
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {
            'items': [
                {
                    'battleTime': '20260614T170200.000Z',
                    'event': {'map': 'Stone Fort'},
                    'battle': {
                        'type': 'soloRanked',
                        'result': 'victory',
                        'teams': [
                            [
                                {'tag': '#SETSTAG', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY', 'trophies': 900}},
                                {'tag': '#ALLY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ALLY2', 'brawler': {'id': self.bull.id, 'name': 'BULL'}}
                            ],
                            [
                                {'tag': '#ENEMY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY3', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ]
                        ]
                    }
                },
                {
                    'battleTime': '20260614T170000.000Z',
                    'event': {'map': 'Stone Fort'},
                    'battle': {
                        'type': 'soloRanked',
                        'result': 'defeat',
                        'teams': [
                            [
                                {'tag': '#SETSTAG', 'brawler': {'id': self.shelly.id, 'name': 'SHELLY', 'trophies': 900}},
                                {'tag': '#ALLY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ALLY2', 'brawler': {'id': self.bull.id, 'name': 'BULL'}}
                            ],
                            [
                                {'tag': '#ENEMY1', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY2', 'brawler': {'id': self.colt.id, 'name': 'COLT'}},
                                {'tag': '#ENEMY3', 'brawler': {'id': self.colt.id, 'name': 'COLT'}}
                            ]
                        ]
                    }
                }
            ]
        }

        # Create manual unlinked match with draft events
        match = Match.objects.create(
            player=player,
            map=self.stone_fort,
            my_brawler=self.shelly,
            mode="Gem Grab",
            result="defeat",
            draft_type="ranked"
        )
        # Create a draft pick event on the manual match
        DraftEvent.objects.create(match=match, type="pick", brawler=self.shelly, team="allied", order=1)

        token = Token.objects.create(user=user)
        self.client.defaults['HTTP_AUTHORIZATION'] = f'Token {token.key}'

        # Call link-api endpoint on the match
        url = reverse('match-detail', kwargs={'pk': match.id}) + 'link-api/'
        response = self.client.post(url)
        self.assertEqual(response.status_code, 200)

        # Verify two matches now exist
        matches = Match.objects.filter(player=player).order_by('api_match_id')
        self.assertEqual(matches.count(), 2)

        self.assertEqual(matches[0].api_match_id, '20260614T170000.000Z')
        self.assertEqual(matches[1].api_match_id, '20260614T170200.000Z')

        # Verify that BOTH matches have the copied draft pick event
        self.assertEqual(DraftEvent.objects.filter(match=matches[0]).count(), 1)
        self.assertEqual(DraftEvent.objects.filter(match=matches[1]).count(), 1)

    def test_ban_mode_and_temporal_decay_suggestions(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.brawlers.models import MetaMapStats

        MetaMapStats.objects.create(
            brawler=self.colt,
            map=self.stone_fort,
            win_rate=0.60,
            pick_rate=0.12,
            category='best_pick',
            trophy_range='Diamond I+',
        )
        MetaMapStats.objects.create(
            brawler=self.shelly,
            map=self.stone_fort,
            win_rate=0.45,
            pick_rate=0.02,
            category='not_recommended',
            trophy_range='Diamond I+',
        )

        # Ban mode should rank Colt #1 even with 0 personal matches
        ban_res = self.client.post(
            reverse('draft-suggest'),
            {'map_id': self.stone_fort.id, 'action_type': 'ban'},
            content_type='application/json',
            HTTP_X_SUPABASE_USER_ID='supabase-test-uid-123',
        )
        self.assertEqual(ban_res.status_code, 200)
        ban_data = ban_res.json()
        self.assertEqual(ban_data['action_type'], 'ban')
        self.assertEqual(ban_data['suggestions'][0]['brawler']['id'], self.colt.id)
        self.assertIn('reasons', ban_data['suggestions'][0])
        self.assertEqual(ban_data['popular_brawler_ids'][0], self.colt.id)

        # Temporal decay: recent wins outweigh older losses
        player = Player.objects.get(supabase_auth_id='supabase-test-uid-123')
        old_dt = timezone.now() - timedelta(days=150)
        for _ in range(3):
            m = Match.objects.create(
                player=player, map=self.stone_fort, my_brawler=self.shelly,
                mode='Gem Grab', result='defeat', draft_type='ranked',
            )
            Match.objects.filter(id=m.id).update(date=old_dt)
        for _ in range(3):
            Match.objects.create(
                player=player, map=self.stone_fort, my_brawler=self.shelly,
                mode='Gem Grab', result='victory', draft_type='ranked',
            )

        pick_res = self.client.post(
            reverse('draft-suggest'),
            {'map_id': self.stone_fort.id, 'action_type': 'pick'},
            content_type='application/json',
            HTTP_X_SUPABASE_USER_ID='supabase-test-uid-123',
        )
        self.assertEqual(pick_res.status_code, 200)
        shelly_sug = next(s for s in pick_res.json()['suggestions'] if s['brawler']['id'] == self.shelly.id)
        # Because recent wins weigh ~1.0 and 150d-old losses weigh ~0.22, A_adjusted_win_rate > 0.55
        self.assertGreater(shelly_sug['components']['A_adjusted_win_rate'], 0.55)





