# Дисплей PLE110 и родственные описания

[Инструкция](README.md) · [Данные по каждому таймингу](report.json) · [Статические проверки](panels.py)

**Целевой профиль для разработки PLE110 — AC274 P3 A0026, 1280×2800.** Это вывод по совокупности источников. Установленная на экземпляре панель и активный режим требуют отдельного измерения. [Официальная спецификация OPPO CN](https://www.oppo.com/cn/smartphones/series-k/k13-turbo-pro/specs/) указывает FHD+ 2800×1280 и максимум 120 Гц. [Карточка OPPO Store](https://store.oppo.com/cn/app/product/index?skuId=35684) перечисляет переключение между 60, 90 и 120 Гц.

При чтении заводского `odm` C.58 в `/etc/sdm_display_resolution_extn.xml` для target sun найдены `PanelResolution 1280×2800` и `ScalingResolution 1080×2362`. Масштабирование не определяет физический размер матрицы. В `/etc/display` есть один файл калибровки QDCM с именем AC274 P3 A0026, а в `/etc/PanelChaplin` обнаружено 25 имён AC274 и ни одного AA610. В более общем `vendor` присутствуют профили LTM для разных моделей. Публичный отчёт содержит только параметры, без таблиц калибровки и команд DSI.

## Что опубликовано в дереве

В каждом из трёх объединённых DTB проверены одинаковые три видеоописания. Порядок DFPS сохранён из DTS для корректного сопоставления шести массивов интервалов синхронизации. Он не задаёт предпочтение пользователя.

| Панель | Пиксели | мм по DTS | Базовый тайминг | Список DFPS, Гц | Секция DSC | Нормальный максимум DCS |
|---|---|---|---:|---|---|---:|
| AC274 P3 A0026 | 1280×2800 | 72×157 | 120 | 120, 90, 60, 30 | 640×40 | 3001 |
| AA610 P3 A0034 | 1272×2772 | 71×157 | 120 | 120, 144, 165, 90, 60, 30 | 636×22 | 3515 |
| AA610 P7 A0034 | 1272×2772 | 72×157 | 120 | 165, 144, 120, 90, 60, 30 | 636×22 | 3001 |

Все три видеоописания задают четыре линии DSI, DSC 1.2, 10 бит на компонент и 8 бит на пиксель после сжатия, две секции на пакет. В отдельном инженерном описании AC274 P3 A0019 EVB используется командный режим 1440×3168. Он не входит в таблицу видеорежимов.

В поле `video_panels` полного отчёта приведены исходные параметры тактирования и интервалы `hfp/hbp/hpw` и `vfp/vbp/vpw`. Горизонтальные значения относятся к периоду до и после импульса синхронизации и его ширине, вертикальные — к соответствующему числу строк. У AC274 фиксированный тайминг совпадает с записью DFPS 120. У AA610 P7 при 120 Гц фиксированные вертикальные интервалы равны 80/26/2, а в таблице DFPS — 84/22/2. Обе схемы дают одинаковую сумму. Автоматически заменять одну другой нельзя.

[Драйвер панели OPPO](https://github.com/oppo-source/android_kernel_modules_and_devicetree_oppo_sm8735/blob/59666025ecd41451b8567296a41c3720093a6e86/vendor/qcom/opensource/display-drivers/msm/dsi/dsi_panel.c#L2190-L2256) читает `qcom,dsi-supported-dfps-list` и соответствующие массивы интервалов. [Драйвер дисплея](https://github.com/oppo-source/android_kernel_modules_and_devicetree_oppo_sm8735/blob/59666025ecd41451b8567296a41c3720093a6e86/vendor/qcom/opensource/display-drivers/msm/dsi/dsi_display.c#L5485-L5500) использует параметры по индексу режима, а [при создании режимов](https://github.com/oppo-source/android_kernel_modules_and_devicetree_oppo_sm8735/blob/59666025ecd41451b8567296a41c3720093a6e86/vendor/qcom/opensource/display-drivers/msm/dsi/dsi_display.c#L7872-L7903) связывает каждый индекс с частотой. Наличие в таблице 30 Гц не гарантирует отдельный режим Android. Наличие 144/165 Гц у AA610 не подтверждает поддержку таких частот на PLE110.

## Как выбирается панель

В [общем описании](https://github.com/oppo-source/android_kernel_modules_and_devicetree_oppo_sm8735/blob/59666025ecd41451b8567296a41c3720093a6e86/vendor/qcom/opensource/display-devicetree/display/tuna-sde-display-common.dtsi#L210) фигурирует AC274 P3 A0026. Позднее [MTP](https://github.com/oppo-source/android_kernel_modules_and_devicetree_oppo_sm8735/blob/59666025ecd41451b8567296a41c3720093a6e86/vendor/qcom/opensource/display-devicetree/display/tuna-sde-display-mtp.dtsi#L196) меняет ссылку `qcom,dsi-default-panel`. В готовом дереве она ведёт к NT37801. [Код выбора](https://github.com/oppo-source/android_kernel_modules_and_devicetree_oppo_sm8735/blob/59666025ecd41451b8567296a41c3720093a6e86/vendor/qcom/opensource/display-drivers/msm/dsi/dsi_display.c#L6575-L6588) при наличии загрузочного параметра ищет узел по имени от UEFI. Ссылка по умолчанию используется в другой ветке кода. Ни одна из отдельных строк сама по себе не идентифицирует установленный модуль.

## Что можно переносить в Android

* Сначала сопоставьте доступные режимы встроенного экрана по ширине, высоте и частоте через `boards.py panels --mode ...`. Программа показывает кандидатов, оставляя `detected_panel` пустым. Частоты отрисовки приложений, частоты сенсорного ввода и логическое разрешение после масштабирования для этой проверки не подходят.
* [Политику Android по частотам](https://source.android.com/docs/core/graphics/multiple-refresh-rate) имеет смысл задавать по режимам, реально предоставленным HWC. Ресурс `config_defaultPeakRefreshRate` влияет на заводскую политику при отсутствии более специфической конфигурации. Он не создаёт аппаратные режимы.
* Физические размеры DTS нельзя напрямую использовать для выбора `ro.sf.lcd_density`. DCS 1–4094 и обычные максимумы — коды подсветки. Коэффициент перехода к нитам из них не выводится. [Драйвер](https://github.com/oppo-source/android_kernel_modules_and_devicetree_oppo_sm8735/blob/59666025ecd41451b8567296a41c3720093a6e86/vendor/qcom/opensource/display-drivers/msm/dsi/dsi_panel.c#L3304-L3322) отдельно читает две верхние границы. У панелей задано обновление яркости после первого кадра и признак `bl-inverted-dbv`.
* В `vendor/etc/displayconfig` C.58 пять XML, привязанных к разным числовым идентификаторам, без явной связи с именем панели. В [AOSP Android 16](https://android.googlesource.com/platform/frameworks/base/+/refs/heads/android16-release/services/core/java/com/android/server/display/DisplayDeviceConfig.java#985) сначала проверяется `product`, затем `vendor`. В каждом ищутся физический ID со стабильным битом, вариант без него и порт. Поэтому общий `display_port_*.xml` в `product` может затенить точный профиль из `vendor`. Генератор не создаёт DDC, не подменяет идентификаторы и не меняет настройки дисплея.
