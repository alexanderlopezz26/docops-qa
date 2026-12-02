import logging

from django.http import HttpResponse

from .domain import PDF_LIMIT

logger = logging.getLogger(__name__)


class UploadLimit:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST":
            try:
                length = int(request.META.get("CONTENT_LENGTH") or "0")
            except ValueError:
                return HttpResponse("Invalid Content-Length.", status=400)
            if length < 0 or length > PDF_LIMIT + 64 * 1024:
                logger.warning("Rejected request exceeding DocOps body limit")
                return HttpResponse("Request exceeds the upload limit.", status=413)
        return self.get_response(request)

class UserLanguage:
    """Apply a user's saved interface language after Django authentication."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.utils import translation

        from .models import UserPreference

        language = request.session.get("docops_language", "en")
        if getattr(request, "user", None) is not None and request.user.is_authenticated:
            saved = UserPreference.objects.filter(user=request.user).values_list("language", flat=True).first()
            if saved:
                language = saved
        if language not in {"en", "es"}:
            language = "en"
        translation.activate(language)
        request.LANGUAGE_CODE = language
        response = self.get_response(request)
        return response
