# Дерево PLE110 для Android 16

Здесь проверяется конфигурация системной части прошивки. Ядро, recovery и vendor живут отдельно. Продукт выбирает `system`, `system_ext` и `product`, использует ARM64, виртуальные A/B и два [оверлея экрана](../device/oppo/OP5E03L1/overlay/). Корневая цепочка доверия телефона и ключи OPPO отсутствуют. В BoardConfig указан только путь к стандартному тестовому ключу AOSP для лабораторного `vbmeta_system`.

| База | Вариант для `stage.py` | Пример выбора |
| --- | --- | --- |
| [LineageOS 23.2](https://github.com/LineageOS/android/tree/34807ee765957d43e81407d7f8cf03fdf77f7009) | `lineage` | `lunch lineage_OP5E03L1-bp4a-user` |
| [AOSP android16-release](https://android.googlesource.com/platform/manifest/+/0a0240e222ce92dbf782219f3fc473137b3dd59c) | `aosp` | `lunch k13_ple110-bp2a-user` |

## Быстрая проверка без Android SDK

Из корня этого репозитория на Linux с Python 3.10+ запустите

```sh
python3 -IB android/test_android.py
```

Проверяются файлы публичного дерева, схемы выбора VINTF, обработка ошибок и разбор контрольных параметров четырёх целей. [Отчёт реального выбора продуктов](targets.json) хранит список ключевых переменных и контрольные суммы файлов. Тесты на синтетических данных можно выполнить без исходников Android.

## Подготовка файлов для одной из баз

Понадобятся отдельная копия исходников Android, чистый путь `device/oppo/OP5E03L1` в ней и две матрицы из собственной копии `PLE110_11.C.58_1580_202609030035`. Используйте отдельную папку для частных данных. Здесь и далее команды рассчитаны на Bash. Переменные `ANDROID`, `IMAGE` и `FLAVOR` задайте для своей сборки. Не держите этот клон внутри исходников Android, иначе система сборки может проиндексировать шаблоны дважды.

```bash
set -euo pipefail
K13="$PWD"
ANDROID="$HOME/android/lineage"
IMAGE="$HOME/stock/c58/system.img"
FLAVOR=lineage
PRIVATE="$K13/out/$FLAVOR"
PROFILE="$PRIVATE/matrices"
umask 077
mkdir -p "$PRIVATE"
mkdir "$PROFILE"
for name in compatibility_matrix.device.xml compatibility_matrix.202504.xml
do
    dump.erofs --cat --path="/system/etc/vintf/$name" "$IMAGE" > "$PROFILE/$name"
done
```

Если файлы уже извлечены из несжатого образа раздела, достаточно указать в `PROFILE` путь к каталогу `system/etc/vintf`. [Индексы и хеши C.58](vintf/c58.json) фиксируют входы и результаты. В первой матрице выбрано 134 экземпляра AIDL, во второй один дополнительный аудиоинтерфейс уровня 202504. Эти записи соответствуют расхождениям, найденным при сравнении заводских служб с Android SDK 36. Список рассчитан для этой конкретной базы. При изменении версии нужно заново проверить набор служб и совместимость.

```bash
test -f "$ANDROID/build/envsetup.sh"
DEST="$ANDROID/device/oppo/OP5E03L1"
python3 -IB android/stage.py --variant "$FLAVOR" --profile "$PROFILE" --out "$DEST"
python3 -IB android/stage.py --variant "$FLAVOR" --profile "$PROFILE" --out "$DEST" --check
```

Без `--check` программа создаёт только новый каталог. Повторная проверка сверяет состав дерева и содержимое каждого файла. Две сгенерированные XML-матрицы должны оставаться в локальной рабочей копии. Не коммитьте их в дерево устройства.

## Проверка через настоящий lunch и Kati

Запустите следующий блок из той же оболочки. Для второй базы используйте другую копию Android, смените `ANDROID` и `FLAVOR=aosp` и повторите подготовку.

```bash
for variant in user userdebug
do
    (cd "$ANDROID" && bash "$K13/android/select.sh" "$FLAVOR" "$variant") \
        > "$PRIVATE/pick-$FLAVOR-$variant.log" 2>&1
done
python3 -IB android/evidence.py --variant "$FLAVOR" --logs "$PRIVATE" \
    --profile "$PROFILE" > "$PRIVATE/result.json"
```

В LineageOS при подключении папки вручную `roomservice.py` может вывести `Trying dependencies-only mode on a non-existing device tree?`. При успешном выборе продукта [envsetup.sh](https://github.com/LineageOS/android_build/blob/e5aaa62172df0f321e68133fa30f42316376bfe8/envsetup.sh#L612-L628) отдельно запрашивает зависимости из манифеста Repo. Локально добавленной папки в манифесте нет. Сверяйте код возврата, `CHECKED_TARGET` и результат проверки `dumpvars`.

После успешного завершения `dumpvars` скрипт записывает `CHECKED_DUMPVARS`. Если вывод прерван или содержит метки разных целей, анализатор отклонит журнал. На проверенных ревизиях переменная `TARGET_RELEASE` в самом выводе Kati пустая. Сценарий отдельно сверяет её в окружении `lunch`.

У AOSP в `PRODUCT_VENDOR_PROPERTIES` есть обязательное `ro.zygote=zygote64` и резервное `ro.zygote?=zygote32`. [Штатный обработчик свойств](https://android.googlesource.com/platform/build/+/874fa586c48ae230ebfcff0df1b9c1b004fa8f7c/tools/post_process_props.py#97) оставляет обязательное значение. На каждой из четырёх целей это правило проверено с реальным списком свойств. Наличие дополнительной записи в другом разделе считается расхождением.

### Версии в эталонном прогоне

| Компонент | LineageOS | AOSP |
| --- | --- | --- |
| build/make | `e5aaa62172df0f321e68133fa30f42316376bfe8` | `874fa586c48ae230ebfcff0df1b9c1b004fa8f7c` |
| build/soong | `9aa045a2aef10b8089e32e847fed26d9aa3d61be` | `533c3c2c9166b49caa556518bb547d8f9acf9594` |
| vendor/lineage | `65256405f4c11b09de127b65ab4dded7ebcb5155` | отсутствует |
| BUILD_ID | `BP4A.251205.006` | `BP2A.250605.031.A2` |
| Уровень обновления платформы | `2026-12-01` | `2025-06-05` |

Эти ревизии характеризуют проверенные компоненты. Манифесты содержат подвижные ссылки. В другой ревизии анализатор может обнаружить расхождение, которое следует изучить перед обновлением эталона. Для AOSP использовалась частичная копия исходников, достаточная для выбора продукта.

## Что считается сборкой

`lunch` и `dumpvars` показывают, что Android нашёл дерево и вычислил параметры продукта. Следующая независимая проверка `m nothing` строит граф зависимостей. Дальше нужны сборка модулей, получение образов, проверка совместимости и испытания загрузки. [Дорожная карта](../ROADMAP.md) отделяет эти уровни. Разработку ведём в собственном репозитории. Официальной поддержки PLE110 со стороны LineageOS нет в объёме выполненной работы.
