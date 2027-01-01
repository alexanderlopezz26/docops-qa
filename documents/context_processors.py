"""Lightweight template context processors for navigation status badges."""

from __future__ import annotations

from django.db import DatabaseError
from django.db.models import Q

from .models import ExceptionTicket


def workspace_badges(request):
    """Expose active exception count for the primary navigation badge without ever failing on DB outages."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {"active_exceptions_count": 0}
    try:
        count = ExceptionTicket.objects.filter(
            Q(owner=user) | Q(assigned_to=user) | Q(escalated_to=user),
            status__in=(
                ExceptionTicket.Status.OPEN,
                ExceptionTicket.Status.IN_REVIEW,
                ExceptionTicket.Status.ESCALATED,
            ),
        ).count()
    except DatabaseError:
        count = 0
    return {"active_exceptions_count": count}
