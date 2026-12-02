import random

from django.core.files.uploadedfile import SimpleUploadedFile

from scripts.generate_documents import expected, make_pdf

from . import services


DEMO_CASES = (
    (101, "native"),
    (102, "inconsistent"),
    (103, "missing"),
)


def seed_demo(actor):
    """Create a small, deterministic set of synthetic orders for one operator."""
    rng = random.Random(730031)
    created = []

    for number, scenario in DEMO_CASES:
        values = expected(number, rng)
        content = make_pdf(values, 0, scenario, rng)
        upload = SimpleUploadedFile(
            f"demo-po-{number:05}.pdf",
            content,
            content_type="application/pdf",
        )
        document, is_new = services.upload(actor, upload)
        if is_new:
            services.process(document, actor)
        created.append(document)

    return created
