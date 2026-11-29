from django.contrib.auth import get_user_model

REVIEWER_GROUP = "Purchase order reviewers"


def eligible_reviewers():
    return get_user_model().objects.filter(is_active=True, groups__name=REVIEWER_GROUP)


def is_reviewer(actor):
    return eligible_reviewers().filter(pk=actor.pk).exists()
