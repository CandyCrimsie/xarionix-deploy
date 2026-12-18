# Staging и production

Подготовьте immutable OCI images Core и Web, при необходимости ERP и map proxy. `CORE_IMAGE`, `WEB_IMAGE` и остальные включённые application images задаются как `repository@sha256:...`. Build contexts добавляются только для development. Базы остаются отдельными named volumes с workspace ownership labels.

Предоставьте сертификат и закрытый ключ Web. Для managed Keycloak задайте отдельный hostname и его сертификат. Оба virtual hosts обслуживает один edge Nginx на общем HTTPS-порту. Public origin требует HTTPS. Оператор организует DNS, доверенную цепочку CA и резервное хранилище за пределами физического диска сервера. ACME по умолчанию не включён.

External Keycloak задаётся через точный HTTPS issuer. Realm организации автоматически не изменяется. Создайте public client с PKCE S256, точными redirect URI `/auth/callback`, post-logout URI `/auth/logged-out`, audience `xarionix-core` и `xarionix-erp` при включённом ERP. MFA ACR должен включать `urn:xarionix:mfa`. TLS verification и серверный Core RBAC обязательны.

Managed realm import создаёт конфигурацию только для новой Keycloak DB. Изменения существующего realm за пределами управляемого browser client остаются задачей оператора.

Перед `upgrade --yes` выберите новые проверенные digests в `.env`. CLI создаёт приватный backup, выполняет migrations и проверяет readiness. При несовместимости используйте проверенный restore в новый project. Rollback image не обещает rollback данных.

```mermaid
sequenceDiagram
  participant Operator
  participant CLI
  participant Backup
  participant Core
  Operator->>CLI: Выбрать проверенные digests
  CLI->>Core: Остановить writers
  CLI->>Backup: Сохранить dumps и CAS
  CLI->>Core: Миграции и запуск
  Core-->>CLI: Readiness
  CLI-->>Operator: Результат doctor
```

TLS keys исходного оператора остаются mode 0600. Для non-root Nginx UID 101 генератор создаёт отдельные read-only copies в каталоге `config/generated` mode 0700 и монтирует только нужные файлы в edge container. Эти copies читаемы внутри контейнера (0444), но недоступны другим host users через приватный parent directory. Не публикуйте generated directory как artifact и не монтируйте его целиком в приложения.

После старта managed realm выполняется ограниченная идемпотентная сверка browser client: точные redirects/web origins, PKCE, MFA ACR и необходимые audiences. Пользователи и realm authentication flows не перезаписываются. External Keycloak никогда не изменяется. При конфликтующем типе client/mapper установка завершается ошибкой.
