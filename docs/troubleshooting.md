# Диагностика

Начните с `./xarionix status` и `./xarionix doctor`. Состояния сервисов получаются из Docker healthchecks и HTTP readiness. `Core authentication` и `ERP OIDC authentication` проверяют реальный отказ без токена. Успешный отказ без токена не заменяет браузерный E2E с подтверждёнными user/company bindings.

`disk_full` требует проверки файловой системы Docker, которая у Docker Desktop находится внутри VM. `up` проверяет свободное место на ней. Для CI runner ранее системный диск 20 ГБ оказался недостаточен для полного Core/Web тестового стека. Global prune и удаление чужих volumes не входят в диагностику.

`port_conflict` требует смены origin/порта собственного окружения. `unhealthy` требует проверки service-specific startup. Wrapper logs выводит только безопасные поля структурированного журнала. Для подробного локального расследования администратор Docker может читать собственные контейнеры, учитывая возможную чувствительность их raw logs.

```mermaid
flowchart TD
  Failed[Ошибка up] --> Doctor[doctor и status]
  Doctor --> Disk{disk_full}
  Disk --> Space[Увеличить диск Docker]
  Doctor --> Backend{Backend unready}
  Backend --> Migration[Проверить migrations и issuer]
  Migration --> Retry[Повторить безопасный up]
  Retry --> Ready[Проверить фактическую готовность]
```
