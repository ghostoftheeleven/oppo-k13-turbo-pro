# Состав заводского recovery PLE110

`inventory.py` читает `recovery`, `vendor_boot` и `vendor` из локальных образов и сохраняет обобщённый отчёт. Перед разбором сверяются размер и SHA-256. Содержимое заводских файлов в отчёт не попадает, телефон не опрашивается.

Отчёты: [A.28](reports/inventory-a28.json) и [C.58](reports/inventory-c58.json).

## Что установлено

| Проверка | A.28, Android 15 | C.58, Android 16 |
| --- | --- | --- |
| Файлы в ramdisk recovery | 635 | 706 |
| Размер ramdisk в LZ4 | 49 698 749 байт | 52 802 005 байт |
| Модули ядра в `vendor_boot` | 492 | 514 |
| Записей в списке модулей recovery | 485 | 505 |
| Модуль Synaptics S3910 | есть | есть |
| Модуль Goodix GT99x6 в списке recovery и архиве | нет | есть |

Общее для обеих сборок:

- `system`, `system_ext`, `product`, `vendor` и `odm` описаны парой записей ext4 и EROFS. Разделы логические, доступны только для чтения, слот выбирается через `slotselect`. В [таблицу TWRP](ple110/device/oppo/OP5E03L1/recovery.fstab) перенесены записи EROFS.
- Для `/boot` и `/recovery` выбор слота указан только в таблице раннего этапа `fstab.qcom`. В `recovery.fstab` этого признака нет, поэтому копировать оттуда строки для записи разделов нельзя.
- `/cache` указывает на `oplusreserve2`. **Это резерв производителя, очищать его как обычный кеш нельзя.**
- `/data` использует F2FS, FBE v2 и ключи с аппаратной защитой. В лабораторном дереве `/data` и расшифровка отсутствуют.
- Объявлены четыре интерфейса AIDL: boot, fastboot, health и сенсор OPPO.
- `init.rc` ссылается на службы сенсора, файлов которых нет по указанным путям: одной в A.28 и двух в C.58. `touchDaemon` есть в обеих сборках.

Наличие `fastbootd` не говорит о возможности разблокировать загрузчик. Наличие модуля в списке не доказывает, что драйвер запускается на конкретном экземпляре.

## Повторить

Нужны Linux, Python 3.10+, `lz4` и `dump.erofs` из erofs-utils. В каталоге должны лежать `recovery.img`, `vendor_boot.img` и `vendor.img` одной сборки.

```bash
set -eo pipefail
python3 -IB recovery/test_inventory.py
python3 -IB recovery/inventory.py --build c58 --stock "$HOME/stock/c58" | cmp - recovery/reports/inventory-c58.json
python3 -IB recovery/inventory.py --build a28 --stock "$HOME/stock/a28" | cmp - recovery/reports/inventory-a28.json
```

Тесты работают на синтетических данных и заводских файлов не требуют.

## Границы

Дополнение C30P01, таблица GPT, активный слот, монтирование, расшифровка, работа служб и драйверов на телефоне не проверялись.
