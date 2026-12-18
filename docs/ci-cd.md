# Проверки deployment workspace

Pipeline не выполняет production deployment. `validate:workspace` запускает stdlib unit-тесты и синтаксическую проверку. `integration:installation` требует настоящий Linux shell runner с rootless Docker, Python 3.12+, Node 22+, npm и системными библиотеками Chromium. Существующие runner registrations не изменяются. Missing runner остаётся видимым pending/failed job.

Задайте полные 40-символьные проверенные `XARIONIX_CORE_REF`, `XARIONIX_WEB_REF`, `XARIONIX_ERP_REF` после публикации соответствующих изменений. Mutable main не используется. Репозитории скачиваются в отдельные sibling checkouts. Для private GitLab нужна read-only job-token allowlist компонентов; credentials берутся только из CI_JOB_TOKEN через временный askpass, не URL/логи. По умолчанию требуется HTTPS. Для существующего GitLab за доверенным private overlay HTTP допускается только с явно заданным `XARIONIX_CI_TRUSTED_HTTP=true`; это доверие сети оператора, не отключение TLS verification.

`DOCKER_HOST` указывает на выделенный rootless **stack** daemon; daemon runtime задаётся отдельно в Core E2E. Не используйте системный socket и production credentials. Runner должен быть ограничен доверенными проектами. Команды не меняют runner и не требуют global prune.

Job собирает Core/Web/ERP из pinned refs, запускает managed Keycloak, проверяет PKCE/MFA/RBAC через Chromium, down/up с сохранением credentials, backup и restore в новый project с сохранением public issuer. В finally удаляются только disposable ресурсы двух project names данного CI_JOB_ID. Artifacts не содержат `.env`, state, dumps или секреты. Core native stateful job отдельно проверяет SQLite и PostgreSQL profiles; существующие security/coverage gates сохраняются.

Локально: `python3 -m unittest discover -s tests -v`, `python3 -m scripts.ci_validate`. Полный rehearsal запускается `CI_JOB_ID=<уникальное число> python3 -m scripts.ci_installation` только из свежего disposable workspace без `.env`. Он занимает выбранные свободные порты и использует sibling исходники. Для основной developer installation используйте обычный CLI.

До commit/push новых изменений этот pipeline фактически не запускался. Отчёт локальных проверок находится в `sprint-6c0-validation.md`.
