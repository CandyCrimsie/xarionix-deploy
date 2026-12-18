# Sprint 6C.0. Результаты реализации и проверки

Работа началась с `xarionix-core` на `e07e7ee2c7eb01e96d51ce4d939dc215236be039`, `xarionix-web` на `6534e2d8fa87cec7dc6e27a73e794ac1959e2f05` и `xarionix-erp` на `a4c82e5b882e565b18ed8a1f619bfdcc3ede097c`. `xarionix-deploy` создан как отдельная директория. Существующие способы самостоятельного запуска сохраняются.

## Установка

`init` проверяет настройки, создаёт приватные файлы и фиксирует идентичность Compose project. `up` проверяет Docker, доступное место, порты и метки владельца, собирает development images или загружает закреплённые production images, применяет Alembic и ждёт запуска приложения. После `init` используется обычный `docker compose up -d`. `doctor` проверяет конфигурацию Compose, healthchecks, issuer, Core и ERP через единую точку входа. Опциональная проверка локального rootless daemon показывает состояние отдельно от готовности платформы.

У каждой подсистемы отдельные PostgreSQL и credentials. ERP использует собственный Redis, числовые идентификаторы и RBAC. Публичный issuer остаётся одинаковым для JWT, даже если ERP и Core используют внутренний транспорт Compose. Связи пользователей и компаний задаёт доверенный оператор. Секреты находятся в `secrets/` и приватных service env files. Web получает только публичный `console-config.json`.

При выключенном ERP отсутствуют его API, PostgreSQL, Redis и proxy тайлов. При необходимости ERP продолжает запускаться по своим указаниям. `backup` сохраняет дампы Core, Keycloak, ERP и подписанные пакеты. `restore` проверяет целостность и создаёт новый проект. Данные PostgreSQL модулей сохраняются отдельно утверждёнными заданиями Core.

## Данные модулей

Профиль `module-api-postgres-v1` требует подписанного storage contract и утверждения плана. Агент создаёт PostgreSQL sidecar для каждой пары installation/epoch. Он использует проверенный non-root OCI-образ, выбранный оператором по точному digest. Остальные части Core не получают пароль module DB. Модуль запускается без сети и доступа к Docker socket. Он получает только свой UNIX-сокет и файл app credential. Миграционный контейнер временно получает отдельную DDL-роль. Имена, тома и роли привязаны к проверенным UUID. Core сохраняет RBAC, approval, generation fencing и аудит.

SDK ограничивает число одновременных соединений, время подключения и запросов. Hello Business PostgreSQL фильтрует данные по проверенному company UUID. Миграции сверяют подписанные hashes и выполняются транзакционно. Backup создаётся штатным `pg_dump`; restore проверяет привязку и SHA-256, создаёт новый epoch и сохраняет старую БД. Удаление установки сохраняет бизнес-данные. SQLite остаётся отдельным профилем. Для Hello schema 1 реализован явный перенос проверенного снимка в новую PostgreSQL installation.

## Исправленные сбои

- Nginx резолвит внутренние имена в ходе работы. При пересоздании Core устаревший IP больше не блокирует запросы. `up` заново открывает изменившиеся bind files, а неизменные файлы сохраняют inode.
- Restore создаёт контейнер Core без неподдерживаемого `compose create --no-deps`. Проверяется состав дампов и CAS, после чего запускается новый проект.
- PostgreSQL provisioning ждёт завершения временного init-процесса. Передача служебных файлов использует выделенный каталог на томе миграций, доступный владельцу. Read-only rootfs модуля и PostgreSQL сохраняется.
- Опциональный proxy карты получает параметры cache/rate и запускается с правами, необходимыми Nginx для смены UID/GID.
- Web CI сверяет обновлённый OpenAPI. Удалён неиспользуемый Spartan CLI с истёкшим исключением Zod. Закреплены исправленные `cross-spawn` и `tar`. High/critical по-прежнему блокируют pipeline.
- Native тесты SQLite и PostgreSQL получают независимые Core DB и Keycloak. Один физический Docker Engine ранее повторно регистрировался в одном каталоге Core и закономерно получал 409.

Для Core пересобраны образы с исправлениями BusyBox, OpenSSL и SQLite из ветки Alpine 3.24. В dev lockfile закреплён исправленный filelock. Digest базы образов сохранён, выходные OCI-образы после сборки проверяет существующий Trivy gate.

## Проверки

| Проверка | Результат |
| --- | --- |
| Core unit и coverage | 928 тестов, 70,25% при пороге 70% |
| Core integration | 116 тестов на реальных PostgreSQL/Keycloak, включая атомарный перенос Hello SQLite → PostgreSQL. Отдельно повторены 19 проверок stack, SQL roles и переноса |
| SDK wheel, Ruff, MyPy, repository checks | Прошли |
| Core security | Bandit, pip-audit для runtime/dev и локальные сборки с Trivy Core/агентов/Hello images прошли. Trivy прошёл для всех семи runtime-кандидатов, включая очищенный PostgreSQL policy image. Проверка истории и рабочего дерева Gitleaks прошла в ходе спринта |
| Web и Console | 781 и 117 unit-тестов. Typecheck, lint, OpenAPI и сборка production image на Node 22 прошли |
| Web security | Полный и production npm audit прошли порог high/critical без исключений. В полном отчёте осталось 14 moderate advisories. Gitleaks истории прошёл |
| Console browser integration | 6 сценариев, включая реальную общую PKCE/MFA сессию с ERP через явные bindings |
| Карта | WebGL, светлая и тёмная темы, DPR 1/2, ошибок браузера нет. Отдельно проверен запуск proxy карты без обращения к поставщику |
| ERP | 611 тестов на отдельных PostgreSQL и Redis. Bandit, pip-audit и Gitleaks истории прошли |
| Deployment workspace | 15 unit-тестов. 12 комбинаций Compose для development/staging/production, managed/external и включённого или выключенного ERP. TLS config проверен реальным non-root Nginx. Чистый Core-only запуск начат штатной командой Compose, restart проверен через CLI |
| Единая установка | Запуск с нуля, PKCE/OTP для администратора и обычного пользователя, down/up, backup и restore в новый проект с повторным входом прошли |
| Native SQLite и PostgreSQL | Оба сценария прошли на Linux rootless Docker с cgroup v2 за 14 минут. Финальный PostgreSQL E2E с собственным отсканированным образом повторно прошёл за 11 минут. Подтверждены SQL grants, отсутствие egress, изоляция компаний, сохранение после restart/upgrade, миграция, запрет несовместимого rollback, restore в новый epoch и сохранение БД после uninstall |

JUnit результатов native прогонов сохранён в локальном Core `reports/stateful-native-6c-dec11.xml` и `reports/postgres-native-6c-dec11.xml`. После тестов оба выделенных daemon сообщили `containers=0`. Регистрация Runner осталась прежней.

## Запуск на чистой VM

1. Установите Docker Engine, Compose 2.24+ и Python 3.12+. Для разработки расположите три checkout рядом с deployment workspace. Для production укажите образы по digest и предоставьте TLS для public endpoints.
2. Выполните `./xarionix init`, `./xarionix up`, `./xarionix doctor`. В managed Keycloak создайте human user с OTP. Core назначает первого Platform Admin доверенной процедурой. См. [первый запуск](quickstart.md) и [production](production.md).
3. Настройте выделенный Linux rootless engine и machine identities. См. [runtime](module-runtime-setup.md). Утвердите установку подписанного пакета Hello Business и отдельный deployment plan с PostgreSQL-профилем.
4. Проверьте локальный bootstrap через `python3 -m unittest discover -s tests -v` и `python3 -m scripts.ci_validate`. Запуск полного изолированного сценария и pinned refs описаны в [CI/CD](ci-cd.md).

GitLab pipeline этих изменений ещё не запускался. Для Web интеграции требуется закреплённый `CONSOLE_CORE_REF` с обновлённым OpenAPI и проверенный `CONSOLE_ERP_REF`. Deployment pipeline требует отдельного проекта или подключения workspace, закреплённых refs Core/Web/ERP и доступа на чтение. Изменения находятся в рабочих деревьях. Production deployment не выполнялся.

Работа внешнего Keycloak со сторонним realm и реальными production-сертификатами зависит от настройки оператора. В этой проверке выполнены внешняя конфигурация и TLS smoke. Ключ поставщика карты не использовался. PostgreSQL V1 хранит локальные логические копии и ограничивает размер dump. Дисковая квота БД и HA отсутствуют. Перенос из SQLite требует остановки writers и утверждения переключения оператором. Поддержка будущих подписанных UI metadata остаётся отдельным этапом.
