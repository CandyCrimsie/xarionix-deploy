# Xarionix Deployment

```bash
./xarionix init
./xarionix up
./xarionix doctor
```

По умолчанию Web открывается по `http://localhost:4200`. Вход выполняется через Keycloak с PKCE и OTP. Создайте human user в realm `xarionix`, настройте OTP и назначьте Platform Admin через штатную доверенную процедуру Core. Раздел `/admin/modules` использует серверные полномочия Core.

Workspace располагается рядом с `xarionix-core`, `xarionix-web`, `xarionix-erp`. Development собирает эти исходники. Staging/production принимают закреплённые OCI images и предоставленные TLS-сертификаты. Python 3.12+ используется только для CLI orchestration. Требуются Docker Compose 2.24+, Docker Engine и свободное место в файловой системе Docker. Для локального полного стенда CLI резервирует минимум 12 ГиБ.

## Команды

| Команда | Действие |
| --- | --- |
| `init` | Проверяет настройки, генерирует недостающие секреты и Compose |
| `render` | Применяет явные изменения `.env` к service configuration |
| `up` | Проверяет Docker, диск, порты, собирает/загружает images, запускает migrations и ждёт readiness |
| `down` | Останавливает свой project с сохранением volumes |
| `restart [service]` | Перезапускает контейнеры и проверяет состояние |
| `status` | Показывает статусы сервисов без Docker Env |
| `logs [service]` | Выводит безопасные поля структурированных сообщений |
| `doctor` | Проверяет платформу, issuer и отказ без токена |
| `backup --yes` | Останавливает writers, сохраняет dumps, CAS и конфигурацию, запускает writers обратно |
| `restore --yes --backup PATH` | Восстанавливает проверенную копию в новый пустой project |
| `upgrade --yes` | Делает backup, останавливает writers, применяет выбранные оператором images и migrations |

Для автоматизации `./xarionix init --non-interactive --env-file input.env`. Образец находится в `.env.example`. Повторный init с теми же настройками сохраняет credentials и workspace identity. Для другого окружения создайте отдельный workspace и project.

Deployment Agent и Gateway Agent настраиваются отдельной доверенной процедурой Linux host. `doctor` явно показывает их состояние. Запуск Core/Web сам по себе ещё не подтверждает готовность исполнения модулей.

Подробности находятся в [quickstart](docs/quickstart.md), [конфигурации](docs/configuration.md), [production](docs/production.md), [backup/restore](docs/backup-restore.md) и [отчёте проверки](docs/sprint-6c0-validation.md).

### Исполняемые страницы 6C.2

Для нового стенда скопируйте .env.example в input.env и задайте XARIONIX_CUSTOM_ASSET_ORIGIN=http://localhost:9040 и XARIONIX_CUSTOM_MODULES=demo-business-lab. Список задаётся через запятую без пробелов. Пустая пара оставляет функцию выключенной. Требуется встроенный Core версии с миграцией 0016 и Web с Bridge V1.

```sh
./xarionix init --non-interactive --env-file input.env
./xarionix up
./xarionix doctor
```

В development порт ресурсов публикуется только на loopback. В staging и production используйте отдельное доменное имя на порту Web и сертификат Web, действительный для обоих имён. Держите сайт без cookies. Не включайте запись URL или трассировку запросов с grant. Проверка doctor ожидает отказ API и запрет кеширования неверного grant. Полная проверка доступа требует установленного и одобренного пакета. Инструкции приведены в xarionix-web/docs/custom-ui-development.md. На существующем рабочем стенде сначала согласуйте изменение конфигурации и резервное копирование.

### Координация Core в Sprint 6D

Встроенный Core получает отдельный Valkey в закрытой сети. `init` и `render`
формируют ограниченный ACL и два приватных секрета для Core и healthcheck.
Повторный `render` сохраняет секреты. Данные Valkey не входят в резервную копию.
При восстановлении coordinator начинает с пустого состояния и требует новых
сеансов агентов и страниц.

Укажите `XARIONIX_CORE_WORKERS=2` в конфигурации для теста параллельной обработки.
`XARIONIX_DB_CONNECTION_BUDGET` задаёт суммарный предел подключений Core.
`doctor` показывает состояние сервиса `coordination` и readiness Core.
Для внешнего Core его coordinator обслуживает оператор внешней установки.
