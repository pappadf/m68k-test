# The reference runner.  Needs a C compiler and zlib — nothing else, so it
# can be dropped straight into your own tree.

CC      ?= cc
CFLAGS  ?= -O2 -std=c11 -Wall -Wextra -Wno-unused-parameter
# strdup, fdopen, fork: POSIX 2008, which -std=c11 alone does not expose.
CPPFLAGS += -Iinclude -Isrc -D_POSIX_C_SOURCE=200809L
LDLIBS  += -lz

SRCS := src/main.c src/json.c src/state.c src/rng.c src/vector.c \
        src/compare.c src/backend_dryrun.c src/backend_harness.c
OBJS := $(SRCS:.c=.o)
BIN  := m68k-runner

all: $(BIN)

$(BIN): $(OBJS)
	$(CC) $(CFLAGS) -o $@ $^ $(LDLIBS)

$(OBJS): include/runner.h

clean:
	rm -f $(OBJS) $(BIN)

.PHONY: all clean
