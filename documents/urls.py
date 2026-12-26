from django.urls import path

from . import views

urlpatterns = [
    path("", views.queue, name="queue"),
    path("samples/load/", views.load_sample, name="load-sample"),
    path("reviews/assigned/", views.assigned_reviews, name="assigned-reviews"),
    path("documents/exports/", views.export_orders, name="export-orders"),
    path("documents/batch/", views.batch_upload, name="batch-upload"),
    path("documents/batch/<uuid:pk>/", views.batch_detail, name="batch-detail"),
    path("documents/<uuid:pk>/", views.detail, name="detail"),
    path("documents/<uuid:pk>/preview/<int:page>/", views.preview, name="preview"),
    path("documents/<uuid:pk>/source/", views.source, name="source"),
    path("documents/<uuid:pk>/export/", views.export, name="export"),
    path("api/v1/documents/", views.api_documents, name="api-documents"),
    path("api/v1/documents/batch/", views.api_batch_upload, name="api-batch-upload"),
    path("api/v1/documents/batch/<uuid:pk>/", views.api_batch_detail, name="api-batch-detail"),
    path("api/v1/documents/exports/", views.api_export_orders, name="api-export-orders"),
    path("api/v1/documents/<uuid:pk>/", views.api_document, name="api-document"),
    path("api/v1/documents/<uuid:pk>/fields/", views.api_fields, name="api-fields"),
    path("api/v1/documents/<uuid:pk>/process/", views.api_process, name="api-process"),
    path("api/v1/documents/<uuid:pk>/export/", views.api_export, name="api-export"),
    path("api/v1/reviews/", views.api_reviews, name="api-reviews"),
    path("api/v1/reviews/<uuid:pk>/assign/", views.api_assign, name="api-assign"),
    path("api/v1/reviews/<uuid:pk>/return/", views.api_return, name="api-return"),
    path("api/v1/reviews/<uuid:pk>/corrections/", views.api_correct, name="api-correct"),
    path("api/v1/reviews/<uuid:pk>/approve/", views.api_approve, name="api-approve"),
]
