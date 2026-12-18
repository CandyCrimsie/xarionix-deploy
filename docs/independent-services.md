# Независимый запуск

Core продолжает запускаться из собственного каталога через `make dev-up`. Его compose.dev.yaml сохраняет самостоятельные Core PostgreSQL и Keycloak.

ERP сохраняет собственный docker-compose.yml и числовые IDs. При standalone запуске используется его существующая password authentication и ERP RBAC. Интеграция с Core включается только явными настройками `PLATFORM_OIDC_ENABLED` и доверенными bindings. Для внутреннего Compose транспорта добавлены `PLATFORM_CORE_INTERNAL` и `PLATFORM_MANAGED_TRANSPORT`, оба выключены по умолчанию. Публичные Core URL и issuer сохраняются как identity boundary.

Web запускается через `npm start` с явно настроенной публичной конфигурацией Core. Недоступный backend приводит к штатному unavailable state. Production image Web содержит один Angular entry point и не хранит client secrets.

```mermaid
flowchart LR
  Web[Angular] --> CoreAPI[Core API UUID context]
  Web --> ERPAPI[ERP API numeric context]
  ERPAPI --> OIDC[Проверка issuer и JWT]
  ERPAPI --> Bindings[Явные user/company bindings]
  Bindings --> RBAC[ERP RBAC]
```
