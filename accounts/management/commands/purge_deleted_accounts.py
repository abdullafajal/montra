from django.core.management.base import BaseCommand

from accounts.deletion import purge_due


class Command(BaseCommand):
    help = "Deletes accounts whose 30-day deletion period has passed (run daily)."

    def handle(self, *args, **options):
        n = purge_due()
        self.stdout.write(f"Deleted {n} account(s).")
