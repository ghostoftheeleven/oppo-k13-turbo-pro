# TWRP для PLE110: лабораторная сборка

**Не для установки.** Проверены структура образа и подпись тестовым ключом AOSP, а не доверие загрузчика OPPO. Виртуальную машину и телефон для проверки загрузки не использовали. Состояние экрана, сенсора, кнопок, ADB и возврат в Android неизвестны.

## Исходники

Используйте отдельное дерево [minimal-manifest-twrp](https://github.com/minimal-manifest-twrp/platform_manifest_twrp_aosp) `twrp-14.1`, не дерево LineageOS. Проверенная ревизия манифеста `cb31ddec08f495d3f70631b22140642d0045ba0d`, AOSP `android-14.0.0_r67`. Манифест содержит подвижные ветки. Контрольные ревизии TeamWin:

- `bootable/recovery`: `426b747737e7ce9e9e17da5b4d2ba883f296aec7`
- `vendor/twrp`: `1b4b1ff73617ff690ea525e1e1955ae9be603cbf`
- `build/make`: `506df226dd003a364916b6b3ee1eb3bf9064f97f` плюс [патч](compression.patch) к `core/Makefile` (AOSP/TeamWin, Apache-2.0). Выбор сжатия нужен и при отключённом отдельном boot ramdisk. Без патча recovery получался несжатым.

## Сборка

Linux x86_64, Bash, `repo`, Git LFS, Python 3, GNU cpio. Из корня этого проекта задайте `port="$PWD/recovery/ple110"`, затем перейдите в пустой каталог без пробелов. Ниже рецепт для свежего дерева; фактическая сборка была инкрементальной с выборочной синхронизацией. JDK 8 нужен для ICU, а Guava исключена из минимального манифеста.

```bash
repo init -u https://github.com/minimal-manifest-twrp/platform_manifest_twrp_aosp.git -b twrp-14.1 --depth=1
repo sync -c -j4
repo sync -c prebuilts/jdk/jdk8
git clone --depth=1 -b android-14.0.0_r67 https://android.googlesource.com/platform/external/guava external/guava
test "$(git -C external/guava rev-parse HEAD)" = 95a504e10064d1cfa0ee5f621485b0f103187a64 || exit 1
git -C build/make apply --check "$port/compression.patch" || exit 1
git -C build/make apply "$port/compression.patch" || exit 1
mkdir -p device/oppo
test ! -e device/oppo/OP5E03L1 || exit 1
cp -R "$port/device/oppo/OP5E03L1" device/oppo/
export ALLOW_MISSING_DEPENDENCIES=true OUT_DIR="$PWD/../tw-out"
source build/envsetup.sh
lunch twrp_OP5E03L1-ap2a-eng && m -j10 recoveryimage
```

API 34 относится только к стенду AP2A, не к заводскому API 35 телефона. Сборка допускает отсутствующие зависимости: было предупреждение об опциональной библиотеке `androidx.camera.extensions.impl` у `CameraExtensionsProxy`. Успешная сборка не гарантирует работу всех служб.

## Проверка на ПК

```bash
set -eo pipefail
img="$OUT_DIR/target/product/OP5E03L1/recovery.img"
bin="$OUT_DIR/host/linux-x86/bin"
"$bin/avbtool" verify_image --image "$img" --key external/avb/test/data/testkey_rsa4096.pem
"$bin/avbtool" info_image --image "$img"
python3 -IB "$port/check_image.py" "$img" "$bin/lz4"
```

Контрольная сборка AP2A.240905.003: 104857600 байт, SHA-256 `b009482df7c9bdebdbbb6ee2357a6b4312c0ca3f284f2a084cdf14caa1b2f230`. Это идентификатор конкретного результата, не требование побайтного совпадения. Заголовок v4, ядро 0 байт, ramdisk LZ4 legacy 27518216 байт. AVB SHA256_RSA4096: в самом образе `Rollback Index Location` равен 0, в конфигурации цепочки указан 1. Цепочка производителя не проверялась.

В архиве есть `init`, recovery AArch64, `linker64` и русский интерфейс. Для прямых зависимостей recovery найдены файлы по именам, динамическая загрузка не проверена. [Таблица](device/oppo/OP5E03L1/recovery.fstab) ограничена пятью логическими EROFS с `ro`. Это не гарантия отсутствия операций записи в TWRP. `/data`, `/cache`, расшифровка и модули производителя не включены.
