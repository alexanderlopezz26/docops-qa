from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError

from documents.reviewers import REVIEWER_GROUP


class Command(BaseCommand):
    help = "Grant or revoke the ability to review assigned purchase orders."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--revoke", action="store_true")

    def handle(self, *args, **options):
        user = get_user_model().objects.filter(username=options["username"]).first()
        if user is None:
            raise CommandError("Unknown operator")
        if options["revoke"]:
            group = Group.objects.filter(name=REVIEWER_GROUP).first()
            if group:
                user.groups.remove(group)
            self.stdout.write(f"Reviewer role revoked for {user.get_username()}")
        else:
            if not user.is_active:
                raise CommandError("Reviewer must be active")
            group, _ = Group.objects.get_or_create(name=REVIEWER_GROUP)
            user.groups.add(group)
            self.stdout.write(f"Reviewer role granted to {user.get_username()}")
