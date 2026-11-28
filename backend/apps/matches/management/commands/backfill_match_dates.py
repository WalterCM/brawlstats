from django.core.management.base import BaseCommand
from apps.matches.models import Match
from apps.matches.utils import parse_battle_time


class Command(BaseCommand):
    help = "Backfill Match.date from api_match_id (Brawl Stars battleTime) for synced matches."

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Count matches that would be updated without writing to the database.',
        )
        parser.add_argument(
            '--batch-size',
            type=int,
            default=500,
            help='Number of rows per bulk_update batch (default: 500).',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        batch_size = max(1, options['batch_size'])

        qs = (
            Match.objects
            .filter(api_match_id__isnull=False)
            .exclude(api_match_id='')
            .only('id', 'date', 'api_match_id')
            .order_by('id')
        )

        to_update = []
        skipped_invalid = 0
        already_matching = 0

        for match in qs.iterator(chunk_size=batch_size):
            parsed = parse_battle_time(match.api_match_id)
            if not parsed:
                skipped_invalid += 1
                continue
            if abs((match.date - parsed).total_seconds()) <= 1:
                already_matching += 1
                continue
            match.date = parsed
            to_update.append(match)

        total_to_update = len(to_update)
        if dry_run:
            self.stdout.write(
                f"[DRY-RUN] Would update {total_to_update} matches "
                f"(already matching: {already_matching}, unparseable: {skipped_invalid})."
            )
            return

        updated = 0
        for i in range(0, total_to_update, batch_size):
            batch = to_update[i:i + batch_size]
            Match.objects.bulk_update(batch, ['date'], batch_size=batch_size)
            updated += len(batch)

        self.stdout.write(
            self.style.SUCCESS(
                f"Updated {updated} matches "
                f"(already matching: {already_matching}, unparseable: {skipped_invalid})."
            )
        )
