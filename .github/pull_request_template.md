## Summary

<!-- What changed and why? -->

## Change type

- [ ] Feature
- [ ] Bug fix
- [ ] Security hardening
- [ ] Database migration
- [ ] Documentation / maintenance
- [ ] CI/CD

## Verification

- [ ] Focused tests passed.
- [ ] Full pytest suite passed.
- [ ] `python manage.py check` passed.
- [ ] `python manage.py makemigrations --check --dry-run` passed.
- [ ] PostgreSQL integration tests passed when database behavior, transactions, or concurrency changed.
- [ ] Browser/accessibility checks were completed when UI behavior changed.

## Data, migrations, and security

- [ ] No credentials, local databases, PDFs, customer data, or generated private files are included.
- [ ] Migration and rollback implications are documented.
- [ ] Access control, CSRF, input validation, and audit implications were reviewed.
- [ ] Local mode remains the default unless the change explicitly updates an approved release gate.

## Release impact

<!-- Deployment impact, operational steps, compatibility, and rollback plan. -->
