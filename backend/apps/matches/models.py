from django.db import models
from django.utils import timezone
from apps.core.models import Player, Brawler, Map

class Match(models.Model):
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name='matches')
    map = models.ForeignKey(Map, on_delete=models.CASCADE, related_name='matches')
    my_brawler = models.ForeignKey(Brawler, on_delete=models.SET_NULL, related_name='matches_played', null=True, blank=True)
    mode = models.CharField(max_length=100)
    result = models.CharField(max_length=20)
    draft_type = models.CharField(max_length=20, default='normal')
    date = models.DateTimeField(default=timezone.now)
    api_match_id = models.CharField(max_length=100, null=True, blank=True)
    series_api_match_id = models.CharField(max_length=100, null=True, blank=True)
    my_brawler_trophies = models.IntegerField(null=True, blank=True)
    is_star_player = models.BooleanField(default=False)

    class Meta:
        indexes = [
            models.Index(fields=['player', 'result']),
            models.Index(fields=['player', 'mode']),
            models.Index(fields=['player', 'my_brawler']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['player', 'api_match_id'],
                name='unique_player_match',
                condition=models.Q(api_match_id__isnull=False)
            ),
        ]

    def __str__(self):
        return f"Match {self.id} - {self.player.name} as {self.my_brawler.name if self.my_brawler else 'Unknown'} ({self.result})"

class DraftEvent(models.Model):
    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name='draft_events')
    type = models.CharField(max_length=10)  # 'ban' or 'pick'
    brawler = models.ForeignKey(Brawler, on_delete=models.CASCADE, related_name='draft_events')
    team = models.CharField(max_length=10)  # 'allied' or 'enemy'
    order = models.IntegerField()  # 1-indexed selection/ban sequence order

    class Meta:
        ordering = ['order']

    def __str__(self):
        return f"{self.match.id} - Order {self.order}: {self.type.upper()} {self.brawler.name} ({self.team})"


class SyncLog(models.Model):
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name='sync_logs')
    status = models.CharField(max_length=16, default='ok')  # 'ok' or 'error'
    api_items_count = models.IntegerField(default=0)
    new_matches_count = models.IntegerField(default=0)
    overlap_count = models.IntegerField(default=0)
    gap_suspected = models.BooleanField(default=False)
    error_message = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        flag = ' [GAP]' if self.gap_suspected else ''
        return f"{self.player.name} ({self.status}) +{self.new_matches_count}{flag}"
