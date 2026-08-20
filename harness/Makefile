# harness/Makefile — the single-step harness.
#
# Links the embeddable model from the pinned m68k-sail submodule
# (`make model` there -> build/m68k_model.{c,h}) together with the Sail C
# runtime and this directory's driver.  No Sail is compiled here and
# nothing upstream is patched.
#
# The one subtlety is the two -D flags below.  The Sail runtime defines
# `emulator_read_mem`/`emulator_write_mem` over its own sparse memory;
# the harness defines them over its own array so that it can see every
# byte the model touches (src/mem.c).  Renaming the runtime's copies at
# compile time keeps both in the binary without a duplicate symbol, and
# without editing a single line of anyone else's source.

SAIL      ?= sail
SAIL_DIR   = $(shell $(SAIL) -dir)
MODEL_DIR ?= ../m68k-sail/build

CC        ?= cc
CFLAGS    ?= -O2 -Wall -Wextra -Wno-unused-parameter
CPPFLAGS  += -I $(SAIL_DIR)/lib -I $(MODEL_DIR) -I include
LDLIBS    += -lgmp -lm

RTS_RENAME = -Demulator_read_mem=sail_rts_emulator_read_mem \
             -Demulator_write_mem=sail_rts_emulator_write_mem

SRCS      := src/main.c src/mem.c src/state.c
OBJS      := $(SRCS:.c=.o)
SAIL_LIB_C = $(wildcard $(SAIL_DIR)/lib/*.c)
SAIL_OBJS  = $(patsubst $(SAIL_DIR)/lib/%.c,build/sail_%.o,$(SAIL_LIB_C))

BIN       := m68k-harness

all: $(BIN)

$(BIN): $(OBJS) build/model.o $(SAIL_OBJS)
	$(CC) $(CFLAGS) -o $@ $^ $(LDLIBS)

# The generated model is 3.9 MB of C; -O2 on it costs minutes and buys
# nothing the harness is waiting for, so it is compiled -O1.
build/model.o: $(MODEL_DIR)/m68k_model.c
	@mkdir -p build
	$(CC) -O1 -w $(CPPFLAGS) -c -o $@ $<

build/sail_%.o: $(SAIL_DIR)/lib/%.c
	@mkdir -p build
	$(CC) $(CFLAGS) -w $(CPPFLAGS) $(RTS_RENAME) -c -o $@ $<

%.o: %.c
	$(CC) $(CFLAGS) $(CPPFLAGS) -c -o $@ $<

$(OBJS): include/harness.h

clean:
	rm -rf build $(OBJS) $(BIN)

.PHONY: all clean
