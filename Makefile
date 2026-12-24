CC      ?= clang
CFLAGS  ?= -O2 -Wall -Wextra -Werror
LDFLAGS ?= -framework ApplicationServices -framework CoreFoundation -lobjc

BUILD_DIR := build
HELPER    := $(BUILD_DIR)/display_mode_helper

.PHONY: all build test install uninstall clean

all: build

build: $(HELPER)

$(HELPER): src/display_mode_helper.c
	@mkdir -p $(BUILD_DIR)
	$(CC) $(CFLAGS) $< $(LDFLAGS) -o $@

test: build
	PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -p 'test_*.py' -v
	zsh -n install.zsh uninstall.zsh scripts/*.command

install:
	./install.zsh

uninstall:
	./uninstall.zsh

clean:
	rm -rf $(BUILD_DIR) tests/__pycache__ src/__pycache__
