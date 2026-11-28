from datetime import datetime, timedelta, timezone as dt_timezone
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from apps.core.models import Brawler, Map, Player
from apps.matches.models import Match
from apps.matches.utils import ingest_player_matches, parse_battle_time


class BattleTimeParsingTests(TestCase):
    def test_parse_valid_battle_times(self):
        dt_ms = parse_battle_time('20260612T143045.000Z')
        self.assertEqual(dt_ms, datetime(2026, 6, 12, 14, 30, 45, tzinfo=dt_timezone.utc))

        dt_no_ms = parse_battle_time('20260612T143045Z')
        self.assertEqual(dt_no_ms, datetime(2026, 6, 12, 14, 30, 45, tzinfo=dt_timezone.utc))

    def test_parse_invalid_battle_time_returns_none(self):
        self.assertIsNone(parse_battle_time(None))
        self.assertIsNone(parse_battle_time(''))
        self.assertIsNone(parse_battle_time('not-a-timestamp'))


class MatchDateIngestionAndBackfillTests(TestCase):
    def setUp(self):
        self.player = Player.objects.create(name='Arc', player_tag='#GQ9U8VR8')
        self.brawler = Brawler.objects.create(id='16000000', name='Shelly', class_name='Damage Dealer')
        self.game_map = Map.objects.create(id='15000007', name='Double Swoosh', mode='Gem Grab', is_ranked=True)

    @patch.dict('os.environ', {'BRAWL_STARS_API_KEY': 'fake-key'})
    @patch('apps.matches.utils.requests.get')
    def test_ingest_player_matches_uses_battle_time_for_date(self, mock_get):
        mock_get.return_value.status_code = 200
        mock_get.return_value.json.return_value = {
            'items': [
                {
                    'battleTime': '20260612T183000.000Z',
                    'event': {'id': 15000007, 'map': 'Double Swoosh', 'mode': 'gemGrab'},
                    'battle': {
                        'type': 'soloRanked',
                        'result': 'victory',
                        'teams': [
                            [
                                {'tag': '#GQ9U8VR8', 'brawler': {'id': 16000000, 'name': 'Shelly', 'trophies': 1000}},
                                {'tag': '#ALLY2', 'brawler': {'id': 16000000, 'name': 'Shelly', 'trophies': 1000}},
                                {'tag': '#ALLY3', 'brawler': {'id': 16000000, 'name': 'Shelly', 'trophies': 1000}},
                            ],
                            [
                                {'tag': '#ENEMY1', 'brawler': {'id': 16000000, 'name': 'Shelly', 'trophies': 1000}},
                                {'tag': '#ENEMY2', 'brawler': {'id': 16000000, 'name': 'Shelly', 'trophies': 1000}},
                                {'tag': '#ENEMY3', 'brawler': {'id': 16000000, 'name': 'Shelly', 'trophies': 1000}},
                            ],
                        ],
                    },
                }
            ]
        }

        ingest_player_matches(self.player)
        match = Match.objects.get(player=self.player, api_match_id='20260612T183000.000Z')
        self.assertEqual(match.date, datetime(2026, 6, 12, 18, 30, 0, tzinfo=dt_timezone.utc))

    def test_backfill_match_dates_command(self):
        stale_date = timezone.now()
        old_match = Match.objects.create(
            player=self.player,
            map=self.game_map,
            my_brawler=self.brawler,
            mode='Gem Grab',
            result='victory',
            api_match_id='20260612T120000.000Z',
            date=stale_date,
        )
        manual_match = Match.objects.create(
            player=self.player,
            map=self.game_map,
            my_brawler=self.brawler,
            mode='Gem Grab',
            result='defeat',
            api_match_id=None,
            date=stale_date - timedelta(days=2),
        )

        dry_out = StringIO()
        call_command('backfill_match_dates', '--dry-run', stdout=dry_out)
        self.assertIn('Would update 1 matches', dry_out.getvalue())
        old_match.refresh_from_db()
        self.assertEqual(old_match.date, stale_date)

        real_out = StringIO()
        call_command('backfill_match_dates', stdout=real_out)
        self.assertIn('Updated 1 matches', real_out.getvalue())
        old_match.refresh_from_db()
        manual_match.refresh_from_db()
        self.assertEqual(old_match.date, datetime(2026, 6, 12, 12, 0, 0, tzinfo=dt_timezone.utc))
        self.assertEqual(manual_match.date, stale_date - timedelta(days=2))
