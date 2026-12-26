# Исходники и границы распространения

[Запуск](README.md) · [Интеграция Android](HARDWARE.md) · [Методика](VERIFICATION.md)

**В этом каталоге распространяются исходники собственных проверок, общедоступные технические сведения и контрольные суммы.** Собственные Python- и C++-файлы доступны по [Apache License 2.0](LICENSE). Условия внешних проектов остаются у их авторов. Комплект не содержит приложений, распакованных XML производителя, библиотек SDK, промежуточного кода генераторов, калибровок, исполняемых файлов тестов или образов разделов.

## Воспроизводимые входы

* [c58.lock.json](c58.lock.json) содержит относительные имена, размеры и SHA-256 заданных входов производителя. Исходная база — `PLE110_16.0.10.600(CN01)` C.58. Для локального повторения нужны собственные законно полученные файлы. Подмена сборки или одного APK не поддерживается. Результаты относятся к заводской базе без попытки определить установленную пользователем версию. Обновлять телефон для анализа не нужно.
* [sdk.lock.json](sdk.lock.json) фиксирует Linux Build Tools 36.0.0, `system-images;android-36;default;x86_64` ревизии 2, образы runtime и i18n APEX, 106 библиотек и компоновщик Bionic. Используйте [официальный SDK Manager](https://developer.android.com/tools/sdkmanager) с условиями SDK. Свежая ревизия образа может отличаться. Проверка останавливается при несовпадении.
* [lineage.lock.json](lineage.lock.json) перечисляет репозитории и версии исходного дерева LineageOS 23.2. Ключи `repositories` — относительные пути от корня локального дерева. По каждому указан адрес исходного репозитория и точный Git-коммит. Нужен исходный набор и соответствующие инструменты Clang и JDK. Полный системный образ LineageOS для проб не нужен. Открытый манифест платформы доступен в [LineageOS/android](https://github.com/LineageOS/android/tree/lineage-23.2).
* [report.json](report.json) содержит только сводные данные и идентификаторы открытых интерфейсов. Хеши наборов заголовков вычисляются по отсортированным относительным путям, размерам и SHA-256 содержимого. Алгоритм реализован в `aggregate_paths` из [common.py](common.py). Эти значения предназначены для сверки повторного эксперимента.

## Привязка к платформе

| Что изучалось | Проверяемый источник |
|---|---|
| Общая архитектура Android | [AIDL Audio HAL](https://source.android.com/docs/core/audio/aidl-implement), [политика звука](https://source.android.com/docs/core/audio/implement-policy), [терморегулирование](https://source.android.com/docs/core/power/thermal-mitigation) |
| Парсер XML, маршруты и AIDL | [LineageOS frameworks/av](https://github.com/LineageOS/android_frameworks_av/tree/132526da922d3a8c0163f8b840ce00006bb149d3/services/audiopolicy/common/managerdefinitions), [движок конфигурации](https://github.com/LineageOS/android_frameworks_av/blob/132526da922d3a8c0163f8b840ce00006bb149d3/services/audiopolicy/engine/config/src/EngineConfig.cpp) |
| Схемы звука и интерфейсы | [LineageOS hardware/interfaces/audio](https://github.com/LineageOS/android_hardware_interfaces/tree/82c9b52a80f1a7bd9cd6797d52d586334bfa6a0d/audio), [XSdc](https://android.googlesource.com/platform/system/tools/xsdc/+/ef55c63066afcba5fd8781c2b056ccbe4c6ce687/) |
| Адаптер QTI и его тип значения | [HalAdapterVendorExtension](https://github.com/LineageOS/android_vendor_qcom_opensource_audio/tree/af06e9427170c7cf089a2f8306dec026d20aba0c/hal_adapter), [VString v1](https://github.com/LineageOS/android_vendor_qcom_opensource_audio-commonsys-intf/blob/7d983f8254cb84c0460e2460bd4fca1cc10a0899/hal_adapter/aidl_api/qti-audio-types-aidl/1/qti/audio/core/VString.aidl) |
| Политика разделов Qualcomm | [device/qcom/sepolicy](https://github.com/LineageOS/android_device_qcom_sepolicy/tree/d903f8e1e0c47ef5a9df528ee98203cac6de6b43/generic/private) |
| Охлаждение OPPO | [Открытый драйвер вентилятора](https://github.com/oppo-source/android_kernel_oppo_sm8735/blob/7107cf3ad21ca6178bd717b18a08e7c2d742d951/drivers/leds/fan/oplus_fan.c), [конфигурация проекта 24067](https://github.com/oppo-source/android_kernel_modules_and_devicetree_oppo_sm8735/blob/59666025ecd41451b8567296a41c3720093a6e86/kernel_platform/qcom/opensource/devicetree/oplus/oplus_misc/oplus-misc-24067.dtsi) |

В исходнике QTI `HalAdapterVendorExtension.cpp`, его заголовке и `VString.aidl` указан **BSD-3-Clause-Clear**. Условия этих файлов отличаются от лицензии собственных тестов. Исходники QTI и собранная с ними программа в комплект не копируются. Сохраняйте промежуточные файлы в личном рабочем каталоге. При самостоятельном распространении другого состава потребуется отдельно проверить лицензии всех применённых компонентов.
