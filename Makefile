CC ?= gcc
CFLAGS_COMMON = -O2 -Wall -Wextra

all: build/drama_sender build/drama_receiver

build:
	mkdir -p build

build/drama_sender: src/drama_sender.c | build
	$(CC) $(CFLAGS_COMMON) -mclflushopt -o $@ $<

build/drama_receiver: src/drama_receiver.c | build
	$(CC) $(CFLAGS_COMMON) -o $@ $<

install-containers: build/drama_sender build/drama_receiver
	mkdir -p /opt/drama_sender /opt/drama_receiver /opt/drama_empty
	cp build/drama_sender /opt/drama_sender/drama_sender
	cp build/drama_receiver /opt/drama_receiver/drama_receiver

clean:
	rm -rf build

.PHONY: all install-containers clean
