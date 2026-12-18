# Первый запуск

Подготовьте sibling checkouts трёх приложений и Python 3.12+. Запустите Docker и выполните команды из README. При init выберите development, managed Keycloak и нужные optional services. Пароли сохраняются в приватном `secrets/`. `docker compose up -d` после init читает обычный сгенерированный `compose.yaml`.

В development порт Web по умолчанию 4200, Keycloak 8090. Если порт занят, измените соответствующий origin и issuer в `.env`, затем выполните `./xarionix up`. Issuer всегда совпадает с публичным адресом realm. Приватный backchannel сохраняет проверку `iss`.

В managed Keycloak создайте human user, задайте начальный пароль и выполните enrollment OTP. Bootstrap-пароль Keycloak нужен оператору для первоначальной настройки Identity Provider. Platform Admin назначается отдельной процедурой Core после идентификации human identity. Используйте `python -m scripts.platform_admin --help` внутри Core и `docs/identity.md` в его репозитории.

Hello Business устанавливается как подписанный `.xpkg` через Core. Для исполнения нужен отдельный rootless Deployment Host с Gateway identity. Новый пакет PostgreSQL явно объявляет engine в SDK metadata и требует профиль `module-api-postgres-v1`.

```mermaid
flowchart LR
  Browser[Web и Keycloak login] --> Edge[Nginx]
  Edge --> Core[Core API]
  Edge --> ERP[Optional ERP]
  Edge --> Angular[Один Angular shell]
  Core --> CoreDB[(Core PostgreSQL)]
  ERP --> ERPDB[(ERP PostgreSQL)]
  Core --> Plans[Утверждённые deployment plans]
  Plans --> Host[Отдельный rootless host]
```
