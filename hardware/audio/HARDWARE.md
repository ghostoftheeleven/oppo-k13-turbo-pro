# PLE110 · что нужно платформе

[Запуск](README.md) · [Нативные пробы](VERIFICATION.md) · [Проверяемые входы C.58](c58.lock.json) · [Данные](report.json)

## Граница между Android и штатными разделами

Для первого продукта с заводским vendor разумно сохранить согласованный набор vendor, ODM, ядра, модулей, DSP и калибровок одной ветки. В системной части проверяются совместимые клиенты этих интерфейсов. Настройки из продуктового RRO не заменяют сервисы HAL и маршрутизацию PAL.

| Раздел C.58 | Статически подтверждено | Что проверить при переносе |
|---|---|---|
| `vendor` | `manifest_tuna.xml`, цель 202404, `audiohalservice.qti`, PAL, AGM, DSP, термослужбы | Состав модулей, совместимость AIDL и VINTF, зависимости динамического загрузчика |
| `odm` | Дополнительные аудиомодули, конфигурация платы, микшер, ACDB, эффекты OPPO, IOplusMisc, термопрофили | Сохранность исходных путей и связей с vendor, доступность нужных версий библиотек |
| `system` | В свойствах два одинаковых объявления `ro.vendor.qti.va_aosp.support=1` | Один согласованный выбор VA, соответствующий контекст. Сверить путь к XML и обработку реального ответа IConfig |
| `system_ext` | Расширения аудио, QTI VString, Java-клиент misc, OplusExSystemService | Отдельный адаптер vendor-параметров и его политика доступа. Службы ColorOS автоматически не появятся |
| `my_product` | DeviceSettings, Audio Effect Center, профили вентилятора и аудиофлаги | Отделять системный интерфейс ColorOS от функций HAL. Привязка жестов, плитки и световых эффектов неизвестна |
| `my_manifest` | Видимая заводская версия C.58 | Не распространять результат без повторной проверки на другие модели и ветки |

### SKU и манифесты

В `vendor:/bin/init.qti.qcv.sh` значения soc_id 655, 681 и 694 дают `tuna`. В `vendor:/etc/init/init.qti.qcv.rc` это имя становится `ro.boot.product.vendor.sku`. Получается `/vendor/etc/vintf/manifest_tuna.xml`. Базовые `manifest.xml` и `manifest_*.xml` в `/odm/etc/vintf` и `/odm/etc` этого образа отсутствуют. При успешном чтении vendor-манифеста [libvintf](https://android.googlesource.com/platform/system/libvintf/+/69c456ea4aa2f503a2904cfbc11f279a3b2efb09/VintfObject.cpp#304) также добавляет фрагменты ODM. Пропуск фрагментов меняет набор модулей.

| Интерфейс | Раздел | Версия AIDL |
|---|---|---|
| `android.hardware.audio.core.IConfig/default` | vendor | 2 |
| `IModule/default`, `r_submix`, `usb`, `bluetooth` | vendor | 2 |
| `IModule/virtual`, `IModule/binaural_record` | odm | 2 |
| `android.hardware.audio.effect.IFactory/default` | vendor | 2 |
| `android.hardware.bluetooth.audio.IBluetoothAudioProviderFactory/default` | vendor | 4 |
| `android.hardware.thermal.IThermal/default` и `android.hardware.light.ILights/default` | vendor | 2 |
| `vendor.oplus.hardware.misc.IOplusMisc/default` | odm | 1 |

Декларация в VINTF показывает предусмотренный интерфейс. Она не доказывает регистрацию службы при запуске. Фрагменты QTI также описывают IAGM, IPAL, IPALEventNotifier и ListenSoundModel. Полный состав проверенного подмножества находится в `stock.hal.declarations`.

## Звук

Служба `vendor.audio-hal-aidl` класса `hal` использует `/vendor/bin/hw/audiohalservice.qti`. [Адаптер Android](https://github.com/LineageOS/android_frameworks_av/blob/132526da922d3a8c0163f8b840ce00006bb149d3/media/libaudiohal/impl/DevicesFactoryHalAidl.cpp#L150-L183) связывает имя `default` с логическим `primary`. [AudioPolicyService](https://github.com/LineageOS/android_frameworks_av/blob/132526da922d3a8c0163f8b840ce00006bb149d3/services/audiopolicy/service/AudioPolicyService.cpp#L207-L228) сначала запрашивает конфигурацию у аудиоподсистемы. XML служит запасным путём. Для нового продукта важен реальный доступный `speaker`, единственный `PRIMARY` и доступные встроенные микрофоны. Включение второго экземпляра `IModule/default` поверх заводского создаёт конфликт.

В ODM основной микс `low_latency_out` описан как PCM 24 бита, стерео, 48 кГц. В vendor он 16-битный. Встроенный `speaker` в ODM объявлен как PCM 16 бит, стерео, 48 кГц. Это разные границы тракта, разрядность фактического сигнала ими не доказывается. Только в ODM присутствуют `record_4ch_aec` и `spatializer`. Только в проверенном vendor имеются FM-пара, `compress_in`, `haptics_out` и `spatial_out`.

### Привязка к плате и динамикам

В `/odm/etc/resourcemanager.xml` 55 различных имён `snd_device_name` после исключения служебного `none`. Все они найдены в `/odm/etc/mixer_paths.xml`. Там 225 именованных путей, 159 внутренних ссылок и 511 записей `ctl`. Каждый из двух микшеров MTP для Tuna и Tuna 7 покрывает только 38 из этих 55 имён. У каждого эталонного MTP собственная таблица согласована по 41 имени. Подмена набора платы таблицей MTP потеряет 17 соответствий.

В том же файле ODM отмечены `speaker_protection_enabled=1`, `oplus_check_speaker`, `speaker_auto_calibration`, перестановка каналов, пять записей поворота SmartPA, четырёхканальное эхоподавление и `fan_support=true`. В двух проверенных таблицах MTP последнего ключа нет. Наличие ключа не устанавливает конкретный механизм подавления шума и не подтверждает прямое управление вентилятором.

В ODM найден `/odm/etc/acdbdata/acdb_cal.acdb`. Маркер аудиопараметров рядом с ним — `Knight-H_20250718_V18`. В файлах свойств значение `ro.oplus.audio.odm.para` различается между ODM (`KnightH_20260528_V19`) и my_product (`KnightH_20250403_V07`). Это разные источники версий. Из сравнения дат нельзя выбрать калибровку или вывести приоритет загрузки. Содержимое ACDB, исправления громкости и записи в микшер проект не предлагает.

### Параметры Qualcomm

В C.58 включено `ro.audio.ihaladaptervendorextension_enabled=true`. [DevicesFactoryHalAidl](https://github.com/LineageOS/android_frameworks_av/blob/132526da922d3a8c0163f8b840ce00006bb149d3/media/libaudiohal/impl/DevicesFactoryHalAidl.cpp#L118-L139) при первом обращении к адаптеру с этим флагом ожидает `android.media.audio.IHalAdapterVendorExtension/default` через `AServiceManager_waitForService`. При отсутствии поставщика обработка параметров может заблокироваться. При выключенном флаге эта обёртка пропускает обращения к расширению.

Для отдельного теста на хосте подходит открытый системный модуль [`qtiaudiohalvendorextn`](https://github.com/LineageOS/android_vendor_qcom_opensource_audio/blob/af06e9427170c7cf089a2f8306dec026d20aba0c/hal_adapter/Android.bp). Проверьте его попадание в `PRODUCT_PACKAGES` вместе с `libaudiohalvendorextn` и `qti-audio-types-aidl-V1-ndk`. Сами по себе присутствие библиотеки и выставленный флаг недостаточны. В частности, [общий рецепт QSSI](https://github.com/LineageOS/android_vendor_qcom_opensource_audio/blob/af06e9427170c7cf089a2f8306dec026d20aba0c/configs/qssi/audio_system_product.mk#L26-L45) выбирает библиотеку и флаг, но не явно отдельный процесс.

1. В целевом `system_ext` проверить исполняемый файл `bin/qtiaudiohalvendorextn`, доступные 64-битные библиотеки, RC и ровно один требуемый интерфейс. Для варианта со службой из LOS проверяется объявление `interface aidl`.
2. Сверить [штатный домен службы Qualcomm](https://github.com/LineageOS/android_device_qcom_sepolicy/blob/d903f8e1e0c47ef5a9df528ee98203cac6de6b43/generic/private/qtiaudiohalvendorextn.te) и [клиента audioserver](https://github.com/LineageOS/android_device_qcom_sepolicy/blob/d903f8e1e0c47ef5a9df528ee98203cac6de6b43/generic/private/audioserver.te#L28-L29). Текущий контекст службы в исходниках LOS — `vendor_audioserver_service`. В C.58 и профиле API 202404 он `audioserver_service`. Нужна проверка именно собранного варианта системной политики и его совместимости, без ослабления ограничений.
3. Только при подтверждённой регистрации совместимого поставщика имеет смысл рассматривать флаг ожидания. Проверить функциональность параметров в обеих областях MODULE и STREAM, а также отдельно Bluetooth. В заводском `system_ext` есть две библиотеки, но нет исполняемого файла и RC под именами выбранного модуля LOS. Упоминания `audio_parameter_parser_service` в `audioserver.rc` не устанавливают, кто регистрирует Binder-интерфейс в ColorOS.
4. Независимо сверить [свойства VA](https://github.com/LineageOS/android_device_qcom_sepolicy/blob/d903f8e1e0c47ef5a9df528ee98203cac6de6b43/generic/private/property_contexts#L32-L33). `ro.vendor.qti.va_aosp.support` и `ro.vendor.qti.va_odm.support` в C.58 имеют те же точные булевы контексты, что и исходники QTI для LOS. Первый флаг влияет на поиск XML, второй находится в ODM.

### Эффекты

В `odm:/etc/audio_effects_config.xml` объявлено 14 библиотек. Для десяти найдены файлы в vendor, для трёх в ODM. В [стандартных 64-битных каталогах](https://github.com/LineageOS/android_hardware_interfaces/blob/82c9b52a80f1a7bd9cd6797d52d586334bfa6a0d/audio/aidl/default/include/effectFactory-impl/EffectConfig.h#L68-L76) `odm`, `vendor` и `system` внутри `lib64/soundfx` не найден используемый `libasphere.so`. Java-библиотека `audiosphere.jar` его не заменяет. В профиле Tuna 11 из 11 имён разрешаются. [Эталонный загрузчик](https://github.com/LineageOS/android_hardware_interfaces/blob/82c9b52a80f1a7bd9cd6797d52d586334bfa6a0d/audio/aidl/default/EffectMain.cpp#L28-L48) также умеет проверять APEX. Проверка имён не доказывает доступность динамических зависимостей или отказ эффекта в реальном HAL.

## Вентилятор и Android Thermal

* В открытом [DTS 24067](https://github.com/oppo-source/android_kernel_modules_and_devicetree_oppo_sm8735/blob/59666025ecd41451b8567296a41c3720093a6e86/kernel_platform/qcom/opensource/devicetree/oplus/oplus_misc/oplus-misc-24067.dtsi#L116-L136) есть аппаратный PWM-вентилятор. [Драйвер OPPO](https://github.com/oppo-source/android_kernel_oppo_sm8735/blob/7107cf3ad21ca6178bd717b18a08e7c2d742d951/drivers/leds/fan/oplus_fan.c#L1042-L1096) регистрирует класс LED. Для поправки оборотов [запрашивается зона shell_back](https://github.com/oppo-source/android_kernel_oppo_sm8735/blob/7107cf3ad21ca6178bd717b18a08e7c2d742d951/drivers/leds/fan/oplus_fan.c#L227-L257), в случае ошибки предусмотрено резервное значение 25. Это не доказательство регистрации устройства охлаждения в Thermal HAL.
* В ODM служба `vendor.misc-aidl-1` объявляет `IOplusMisc/default`. Её init-файл при `boot` задаёт владельца `system:system` для `state`, `speed`, `rpm`, `level`, `check_period` в `/sys/class/leds/fan/`. Ещё два узла, `device_id` и `rpm_table`, относятся к фазе `post-fs-data`. В vendor определён тип `oplus_fan_sysfs`. Проверены только явные CIL-правила чтения файлов для `hal_oplus_misc_aidl_default`, `factory`, `system_app_202404`. Фактический доступ приложения этим не установлен. Два сервиса в `vendor:/etc/init/init_fan_service.rc` отмечены `disabled` и `oneshot`, прямого упоминания этого пути там нет.
* В `my_product:/etc/fan_configs/fan_configs.xml` версии 20250912 есть 16 сценариев. Среди них NoiseReduction со ступенью 0, NoiseReductionInGame и FullSpeed со ступенью 5, RiderModeWithHBM со ступенью 6. Это уровни сценариев ColorOS. Они не измеряют обороты и не равны статусу Android Thermal.
* В трёх файлах ODM нет прямого упоминания `fan`. Таблица `temperature_profile/sys_thermal_control_config.xml` версии 2026052201 содержит 1 206 записей `gear_config`. Рядом есть профиль защиты `sys_high_temp_protect_OPPO_24067.xml` версии 2020043017. В `ThermalServiceConfig/sys_thermal_config.xml` версии 2018101710 встречается `thermal_zone84/temp`. Номер зоны зависит от порядка регистрации и не годится как устойчивый идентификатор. Пустой от инструкций `vendor:/etc/thermal-engine.conf` не исключает работу `thermal-engine-v2` и `IThermal/default`.
* [Android ThermalManagerService](https://github.com/LineageOS/android_frameworks_base/blob/9267ac4a5fd7a2480466c486f956b5c1698b147d/services/core/java/com/android/server/power/thermal/ThermalManagerService.java#L691-L718) проверяет `DEVICE_POWER` для списка устройств охлаждения. Стандарт [IThermal v2](https://github.com/LineageOS/android_hardware_interfaces/blob/82c9b52a80f1a7bd9cd6797d52d586334bfa6a0d/thermal/aidl/aidl_api/android.hardware.thermal/2/android/hardware/thermal/IThermal.aidl) предусматривает получение информации и уведомления. Даже для типа FAN значение `CoolingDevice.value` обозначает состояние ограничения, его нельзя автоматически интерпретировать как RPM.

### Что видно по трём манифестам

| Пакет | Версия | Связь |
|---|---|---|
| `com.oplus.devicesettings` | 16.500.010 | В my_product объявлены плитка, экран вентилятора и подсветки, настройки звука вентилятора и службы уведомления и восстановления |
| `com.oplus.audio.effectcenter` | 16.1.28 | В my_product объявлены системный shared UID, AudioxService, доступ к системным настройкам звука и подсветке |
| `com.oplus.exsystemservice` | 1.4.5 | В system_ext объявлены системный shared UID и необязательная библиотека `vendor.oplus.hardware.misc-V1`. В выбранных privapp-записях есть STATUS_BAR и SUBSCRIBE_TO_KEYGUARD_LOCKED_STATE |

Манифест показывает запрос или объявление, а не фактическую выдачу прав и путь вызова. В ODM и system_ext ссылки на Java-библиотеку misc ведут в system_ext. При замене этого раздела согласованность зависимостей требует отдельной проверки. Без подтверждённого интерфейса нет оснований воспроизводить фирменное управление охлаждением. Перенос системных APK, выдача им дополнительных прав и замена тепловых таблиц не входят в этот рецепт.

### Критерии готовности

До заявления поддержки на железе нужны подтверждённая регистрация служб, устойчивый запуск audioserver, достижимый выход и активный вход, рабочие отдельные маршруты связи, USB и Bluetooth, проверенные регулировка и защита громкости, калибровка и защита динамиков, корректная телеметрия температуры и независимая работа штатной защиты. Декларации `android.hardware.audio.low_latency` и `android.hardware.audio.pro` в vendor не служат измерением задержки. До отдельной проверки режимы вентилятора и RGB в новой ОС следует считать неподтверждёнными.
