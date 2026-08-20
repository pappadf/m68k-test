/*
 * mem.c — the harness owns memory, and therefore sees every byte.
 *
 * m68k-sail reaches memory through exactly two functions
 * (model/mem.sail): `phys_read_byte` and `phys_write_byte`, both of which
 * are one byte wide and both of which bottom out in the Sail C runtime's
 * `emulator_read_mem` / `emulator_write_mem`.  The harness defines those
 * two itself, so:
 *
 *   - memory is a plain array here rather than the runtime's sparse map,
 *     which makes `FILL` and the window diff cheap; and
 *   - the memory footprint of a step is **exact**, byte for byte, with no
 *     change to the model.  powerpc-sail needed a three-call-site Sail
 *     patch for the same information; here the runtime's own platform
 *     seam gives it away for nothing.
 *
 * The runtime's copies are renamed out of the way at compile time (see
 * harness/Makefile: -Demulator_read_mem=...), not deleted, so nothing
 * about the upstream tree changes.
 */

#include <stdlib.h>
#include <string.h>

#include "sail.h"
#include "rts.h"

#include "harness.h"
#include "m68k_model.h"

static uint8_t *ram;

/*
 * The half-open span of the store anything has written since the last
 * zeroing.  `RESET` clears memory, and clearing all 16 MiB on every
 * command was the harness's single largest cost: a step is tens of
 * microseconds of model and was a millisecond of memset, which capped
 * throughput at about 900 steps a second and made a generation run four
 * times longer than the model needed.  Tracking what was actually
 * touched costs two comparisons per byte written and clears, in
 * practice, the 64 KiB test window.
 */
static uint32_t dirty_lo = MEM_SIZE, dirty_hi;

static inline void soil(uint32_t addr, uint32_t len)
{
  /* Clamped to the store, because the addresses that reach here are not
   * all inside it: an 020+ can drive all 32 address lines, and a
   * candidate with a random address register does.  An unclamped span
   * made the next RESET memset four gigabytes from a 16 MiB buffer. */
  if (addr >= MEM_SIZE) return;
  uint64_t end = (uint64_t)addr + len;
  if (end > MEM_SIZE) end = MEM_SIZE;
  if (addr < dirty_lo) dirty_lo = addr;
  if (end > dirty_hi) dirty_hi = (uint32_t)end;
}

/* Recording is off by default: the harness's own set-up traffic (RESET
 * reading the reset vector, OPCODE placing instruction bytes, DIS walking
 * the stream) is not the instruction's footprint and must never be
 * reported as one. */
static bool recording;
static access_t acc[MAX_ACCESSES];
static size_t n_acc;
static bool overflow;

/* Window snapshot, for the `M` lines. */
static uint8_t *snap;
static uint32_t snap_base, snap_size;

void mem_init(void)
{
  ram = calloc(MEM_SIZE, 1);
  if (!ram) {
    fputs("harness: out of memory allocating the 16 MiB store\n", stderr);
    exit(1);
  }
}

void mem_zero(void)
{
  if (dirty_lo < dirty_hi) memset(ram + dirty_lo, 0, dirty_hi - dirty_lo);
  dirty_lo = MEM_SIZE;
  dirty_hi = 0;
}

void mem_poke(uint32_t addr, uint8_t v)
{
  if (addr < MEM_SIZE) { ram[addr] = v; soil(addr, 1); }
}
uint8_t mem_peek(uint32_t addr) { return addr < MEM_SIZE ? ram[addr] : 0; }

/*
 * The fill stream.  SplitMix64, chosen because it is eight lines in both
 * C and Python and has no state beyond a single uint64 — the generator
 * has to reproduce it exactly (generator/core/state.py) to know what is
 * in the window without the harness telling it, and a filled 64 KiB
 * window as a `MEM` line costs 131,072 characters per step.
 */
uint64_t fill_next(uint64_t *state)
{
  uint64_t z = (*state += 0x9E3779B97F4A7C15ULL);
  z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
  z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
  return z ^ (z >> 31);
}

/*
 * Fill a range from that stream.  Byte i of the range comes from word
 * i/8 of the stream, little-end first — a definition the generator can
 * evaluate for any single byte without materialising the range.
 */
void mem_fill(uint32_t addr, uint32_t len, uint64_t seed)
{
  uint64_t s = seed;
  uint32_t i = 0;
  soil(addr, len);
  while (i < len) {
    uint64_t w = fill_next(&s);
    for (uint32_t b = 0; b < 8 && i < len; b++, i++) {
      if (addr + i < MEM_SIZE) ram[addr + i] = (uint8_t)(w >> (8 * b));
    }
  }
}

/* --- footprint ----------------------------------------------------------- */

void mem_record_begin(void) { recording = true; n_acc = 0; overflow = false; }
void mem_record_end(void) { recording = false; }
bool mem_record_overflowed(void) { return overflow; }

const access_t *mem_accesses(size_t *n) { *n = n_acc; return acc; }

/*
 * Is this read the instruction stream?
 *
 * `fetch_iword` (model/fetch.sail) reads two bytes at FETCH_PC and only
 * then advances the cursor, so at the moment of the callback the cursor
 * still names the word being fetched.  A read at FETCH_PC or FETCH_PC+1
 * is therefore a fetch, exactly — no heuristic about "addresses near the
 * PC" and no dependence on how many extension words an instruction has.
 *
 * The one imprecision, stated because it is real: a *data* read that
 * happens to target the next unfetched instruction word — a PC-relative
 * operand aimed at the instruction's own tail — is attributed to the
 * fetch.  It costs an `accesses` entry, which is informative
 * (spec/FORMAT.md §4.5), and never changes a vector's `initial` or
 * `final`.
 */
static bool is_fetch(uint32_t a)
{
  uint32_t fp = (uint32_t)zFETCH_PC;
  uint32_t fpm = fp & 0x00FFFFFFu;
  return a == fp || a == fp + 1 || a == fpm || a == fpm + 1;
}

static void record(acc_kind kind, uint32_t addr)
{
  if (!recording) return;
  /* Coalesce with the previous run when it continues it.  A word access
   * is two byte callbacks at consecutive addresses; a MOVEM is dozens. */
  if (n_acc > 0) {
    access_t *last = &acc[n_acc - 1];
    if (last->kind == kind && last->addr + last->len == addr) {
      last->len++;
      return;
    }
  }
  if (n_acc == MAX_ACCESSES) { overflow = true; return; }
  acc[n_acc].kind = kind;
  acc[n_acc].addr = addr;
  acc[n_acc].len = 1;
  n_acc++;
}

/* --- window snapshot ----------------------------------------------------- */

void mem_snapshot(uint32_t base, uint32_t size)
{
  if (snap_size != size) {
    free(snap);
    snap = malloc(size);
    if (!snap) { fputs("harness: out of memory\n", stderr); exit(1); }
    snap_size = size;
  }
  snap_base = base;
  memcpy(snap, ram + base, size);
}

void mem_diff(void (*emit)(uint32_t addr, const uint8_t *bytes, uint32_t len))
{
  uint32_t i = 0;
  while (i < snap_size) {
    if (ram[snap_base + i] == snap[i]) { i++; continue; }
    uint32_t start = i;
    while (i < snap_size && ram[snap_base + i] != snap[i]) i++;
    emit(snap_base + start, ram + snap_base + start, i - start);
  }
}

/* --- the Sail runtime's platform seam ------------------------------------ */

void emulator_read_mem(lbits *data, const uint64_t addr_size,
                       const sbits addr, const mpz_t n)
{
  uint64_t len = mpz_get_ui(n);
  uint32_t a = (uint32_t)addr.bits;
  uint64_t r = 0;
  for (uint64_t i = len; i > 0; i--) {
    r = (r << 8) | (uint64_t)mem_peek(a + (uint32_t)(i - 1));
  }
  for (uint64_t i = 0; i < len; i++) {
    record(is_fetch(a + (uint32_t)i) ? ACC_FETCH : ACC_READ, a + (uint32_t)i);
  }
  sbits res = { .len = len * 8, .bits = r };
  RECREATE_OF(lbits, sbits)(data, res, true);
  (void)addr_size;
}

bool emulator_write_mem(const uint64_t addr_size, const sbits addr,
                        const mpz_t n, const lbits data)
{
  uint64_t len = mpz_get_ui(n);
  uint32_t a = (uint32_t)addr.bits;
  uint64_t v = (len * 8 <= 64) ? CONVERT_OF(fbits, lbits)(data, true)
                               : mpz_get_ui(*data.bits);
  for (uint64_t i = 0; i < len; i++) {
    mem_poke(a + (uint32_t)i, (uint8_t)(v >> (8 * i)));
    record(ACC_WRITE, a + (uint32_t)i);
  }
  soil(a, (uint32_t)len);
  (void)addr_size;
  return true;
}
