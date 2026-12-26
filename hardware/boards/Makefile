# SPDX-License-Identifier: GPL-2.0-only
# Run in this directory. Paths under the working tree are passed verbatim.
.DEFAULT_GOAL := help
PYTHON ?= python3
BOARDS = "$(PYTHON)" -B boards.py $(if $(WORK),--work "$(WORK)")
.PHONY: help prepare offline build verify identify matrix panels export check-export test integration
help:
	@printf '%s\n' 'prepare      Получить минимальные исходники с проверкой SHA-256' \
	'offline      Проверить наличие исходников локально' \
	'build        Собрать экспериментальные DT и применить оба механизма Android' \
	'verify       Проверить результат. Можно задать REFERENCE=...' \
	'identify     Ввод DTB=10 DTBO=0 и дополнительно STOCK=...' \
	'matrix       Вывести комбинации селекторов' \
	'panels       Вывести таблицы режимов' \
	'export       Экспорт в новую приватную папку OUT=...' \
	'check-export Проверить приватную папку OUT=...' \
	'test         Автономные тесты' \
	'integration  Сквозные тесты с WORK=... и при необходимости REFERENCE=...'
prepare:
	$(BOARDS) prepare $(if $(SOURCES),--sources "$(SOURCES)")
offline:
	$(BOARDS) prepare --offline $(if $(SOURCES),--sources "$(SOURCES)")
build:
	$(BOARDS) build $(if $(CLANG),--clang "$(CLANG)")
verify:
	$(BOARDS) verify $(if $(REFERENCE),--reference "$(REFERENCE)")
identify:
	$(BOARDS) identify --dtb-index "$(DTB)" --dtbo-index "$(DTBO)" $(if $(STOCK),--stock "$(STOCK)")
matrix panels:
	$(BOARDS) $@
export:
	@test -n "$(OUT)" || { echo "Укажите OUT для новой папки"; exit 1; }
	$(BOARDS) export --out "$(OUT)"
check-export:
	@test -n "$(OUT)" || { echo "Укажите проверяемый каталог OUT"; exit 1; }
	$(BOARDS) check-export --dir "$(OUT)"
test:
	"$(PYTHON)" -B test_boards.py
integration:
	@test -n "$(WORK)" || { echo "Укажите WORK от предыдущей сборки"; exit 1; }
	PLE110_STOCK="$(STOCK)" PLE110_TEST_WORK="$(WORK)" PLE110_REFERENCE="$(REFERENCE)" "$(PYTHON)" -B test_boards.py
