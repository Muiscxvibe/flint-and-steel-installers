# Needs the ps5-payload-dev SDK: make PS5_PAYLOAD_SDK=/path/to/sdk
include $(PS5_PAYLOAD_SDK)/toolchain/prospero.mk
CFLAGS := -Wall -O2
all: ps4plugins.elf
ps4plugins.elf: main.c pt.c pt.h
	$(CC) $(CFLAGS) -o $@ main.c pt.c
