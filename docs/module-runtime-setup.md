# Rootless Runtime

На отдельном Linux host настройте rootless Docker с cgroup v2 delegation. Системный Docker socket в контейнер модуля не передаётся. Для проверки используйте штатный `python -m scripts.deployment_agent.preflight` из Core с точными socket, engine ID, host ID и platform.

Создайте Deployment Host через Core и привяжите отдельные machine identities Deployment Agent и Gateway Agent. Ограничьте их audiences и client credentials. Эти credentials сохраняются в приватной конфигурации агентов и не поступают Web или бизнес-модулю. Выполните соответствующие Core native E2E до использования host для модулей.

Соберите PostgreSQL policy image из `xarionix-core/deploy/module-postgresql/Dockerfile` на доверенном build host. Для точного тега собранного кандидата выполните `python -m scripts.ci trivy --image <тег>` из Core. Загрузите проверенную сборку в выделенный rootless engine. Для разработки получите локальный image ID через `docker image inspect --format '{{.Id}}' <тег>`. Для production используйте опубликованную в доверенном registry ссылку по digest. Укажите значение в `XARIONIX_DEPLOYMENT_POSTGRES_IMAGE` агента. Агент принимает именно выбранный артефакт с меткой policy и UID 70.

Профиль запускает PostgreSQL sidecar каждой installation с отдельными data/socket/credential volumes. Оба контейнера имеют NetworkMode none. Runtime получает UNIX socket и собственный app credential. Миграционный helper получает отдельный DDL credential на время approved operation.

Для локальной диагностики в Linux укажите `MODULE_RUNTIME_ENABLED=true`, `RUNTIME_SOCKET`, `RUNTIME_ENGINE_ID` и `RUNTIME_HOST_ID` в deployment workspace. `doctor` сверит отдельный Docker daemon, его identity, cgroup v2, seccomp, лимиты и принадлежность контейнеров выбранному host. Для PostgreSQL задайте в workspace тот же digest или локальный ID через `RUNTIME_POSTGRES_IMAGE`. Doctor проверит образ, UID и policy label. Готовность агентов и выполнение бизнес-запросов подтверждаются отдельно через Core и native E2E.

```mermaid
flowchart LR
  Core[Core approved plan] --> Agent[Deployment Agent]
  Agent --> Runtime[Module process network none]
  Agent --> PG[PostgreSQL sidecar network none]
  Runtime --> Socket[Owned read-only UNIX socket mount]
  Socket --> PG
  Agent --> Helper[Transient migration helper]
  Helper --> PG
```
