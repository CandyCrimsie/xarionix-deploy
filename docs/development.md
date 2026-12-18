# Development

`./xarionix up` собирает исходники sibling checkouts, затем запускает databases, migrations, Keycloak, Core и optional ERP. Перед edge startup проверяется `nginx -t`. Все контейнеры имеют project-scoped имена. Порты PostgreSQL и Redis наружу не публикуются.

Конфигурация генерируется атомарно. Неизменившиеся файлы сохраняют inode, что важно для file bind mounts Docker Desktop. Изменение пользовательской конфигурации меняет revision label сервисов. Edge пересоздаётся при up и использует Docker DNS resolver для повторного разрешения адресов после restart backend.

Для тестового окружения с другими портами используйте отдельную копию workspace и уникальный `XARIONIX_PROJECT`. Внешние абсолютные build contexts можно предварительно заменить закреплёнными development images, если sibling исходники отсутствуют. Staging/production используют digest-pinned images.

```mermaid
flowchart TD
  PG[Core PostgreSQL] --> Migrate[Alembic]
  IdentityDB[Keycloak PostgreSQL] --> KC[Keycloak]
  Migrate --> Core[Core readiness]
  KC --> Core
  ERPDB[Optional ERP PostgreSQL] --> ERP[ERP]
  Redis[Optional Redis] --> ERP
  Core --> Web[Nginx и Web]
  ERP --> Web
```
