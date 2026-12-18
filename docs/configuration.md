# Конфигурация и секреты

`.env` содержит пользовательские настройки и имеет mode 0600. CLI разбирает ограниченный набор `XARIONIX_*` без shell execution. `config/generated` содержит service-specific env, Nginx, browser config и realm import. `secrets` имеет mode 0700, файлы mode 0600. `state/identity.json` связывает workspace UUID с неизменяемым Compose project.

Основные переменные перечислены в `.env.example`. Дополнительно доступны `CORE_URL`, `ERP_URL` для существующих HTTPS services, `ERP_DATABASE_HOST/PORT/NAME/USER` для существующей ERP DB, `CORE_IMAGE/WEB_IMAGE/ERP_IMAGE/MAP_IMAGE`, TLS paths и `MIN_FREE_GIB`. Имена в `.env` имеют префикс `XARIONIX_`. Подключение existing ERP DB требует `ERP_EXISTING_DATA_APPROVED=true`, поскольку штатный ERP startup выполняет schema upgrade. Перед этим оператор делает backup рабочих данных.

При интерактивном `init` пароль внешней ERP DB и ключ картографического провайдера вводятся скрыто. Для автоматической установки заранее создайте нужные файлы `secrets/erp-db` и `secrets/map-provider-key` с mode 0600. Каталог `secrets` должен иметь mode 0700. При включённой карте укажите `MAP_KEY_CONFIGURED=true`. В staging и production подключение к внешней ERP DB требует TLS с проверкой hostname и доверенным системным CA.

Общие passwords между Core, Keycloak и ERP отсутствуют. PostgreSQL использует Compose secrets для bootstrap. Core/ERP/Keycloak пока требуют env-пароли, поэтому генератор создаёт отдельные приватные env files для каждого сервиса. Значения видны администратору Docker через inspect и окружение процесса. Доступ к Docker daemon является доверенной административной границей. Angular получает только публичную конфигурацию.

Повторный init сохраняет секреты. Ротация SQL credentials требует отдельной операции DBA с согласованным ALTER ROLE, обновлением файла и restart сервисов. Изменение файла секрета само по себе не меняет пароль существующей БД. CLI не выполняет скрытую ротацию.

```mermaid
flowchart TD
  User[Пользовательский env] --> Validate[Валидация]
  Secrets[Приватные service secrets] --> Render[Генератор]
  Validate --> Render
  Identity[Workspace identity] --> Render
  Render --> Compose[Compose topology]
  Render --> Config[Service-specific configuration]
  Render --> Public[Публичная browser configuration]
```
