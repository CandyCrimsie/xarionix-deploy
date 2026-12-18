# Backup и restore

`./xarionix backup --yes` останавливает активные Core, ERP и Keycloak writers, сохраняет PostgreSQL logical dumps, CAS, `.env` и service secrets в приватный каталог `backups/`. Manifest содержит SHA-256 dumps и CAS files. После успешного или неуспешного backup writers запускаются обратно.

Restore выполняется через `./xarionix restore --yes --backup ABSOLUTE_PATH` в новом workspace с новым project. CLI отказывается принимать project с контейнерами или уже существующими volumes, проверяет hashes и копирует приватные исходные credentials перед инициализацией fresh databases. Существующая установка сохраняется для проверки оператором. После restore выполните up и doctor.

External ERP database обслуживается отдельной утверждённой DBA-процедурой. При наличии module databases используйте их approved backup/restore plans отдельно. Обычный platform backup не объявляется полным, если обнаружены module DB, требующие отдельного экспорта.

Локальная копия на том же диске полезна для проверки обновлений. Для восстановления после потери сервера храните проверенный export на отдельном защищённом носителе. Логические dumps не предоставляют WAL/PITR.

```mermaid
flowchart LR
  Live[Текущая установка] --> Stop[Остановить writers]
  Stop --> Dump[Logical dumps и CAS]
  Dump --> Hash[Проверить hashes]
  Hash --> Fresh[Новый project]
  Fresh --> Restore[Restore в fresh databases]
  Restore --> Check[Readiness и проверка данных]
  Check --> Switch[Решение оператора о переключении]
```
