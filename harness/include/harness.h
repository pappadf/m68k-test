/*
 * harness.h — the single-step harness's internal interfaces.
 *
 * The harness is a C driver linked against the embeddable model
 * (m68k-sail's `make model` product, build/m68k_model.{c,h}).  It reads a
 * line-oriented command stream on stdin and writes a line-oriented
 * response stream on stdout: the wire protocol of docs/DECISIONS.md §4,
 * documented as built in generator/HARNESS.md.
 *
 * It contains no Sail code and patches nothing upstream.  The model is
 * reached two ways, both of them documented surfaces of m68k-sail:
 *
 *   - `api_*` (model/api.sail) for architected state and stepping;
 *   - the Sail C runtime's `platform_read_mem` / `platform_write_mem`,
 *     which the harness *defines itself* so that memory lives here and
 *     every byte the model touches is observed exactly.
 */
#ifndef M68K_HARNESS_H
#define M68K_HARNESS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

/* --- memory ------------------------------------------------------------- */

/*
 * Flat backing store for the low 16 MiB.  That is the whole address space
 * a 68000/010 can drive (24 address lines) and far more than the 64 KiB
 * test window (spec/FORMAT.md §7), so every address a well-formed vector
 * can name is backed.  An 020+ can drive all 32 bits; an access above the
 * store reads as zero and is still *recorded*, which is what lets the
 * generator reject the candidate rather than silently emit a vector whose
 * footprint left the window.
 */
#define MEM_SIZE 0x01000000u

/* One recorded byte-run of memory traffic. */
typedef enum { ACC_READ, ACC_WRITE, ACC_FETCH } acc_kind;

typedef struct {
  acc_kind kind;
  uint32_t addr;
  uint32_t len;
} access_t;

/*
 * How many runs one step may produce before the footprint is no longer
 * trustworthy.  MOVEM.L moving all 16 registers to a predecrement area is
 * one 64-byte run; a 68020 memory-indirect address mode with a full frame
 * push is a handful more.  512 is far above anything the family can do in
 * one instruction, so hitting it means the candidate went somewhere wild.
 * Overflow is reported, never rounded off: an unreported access is
 * exactly the silence that produces a wrong read-set.
 */
#define MAX_ACCESSES 512

void mem_init(void);
void mem_zero(void);
/* Write/read without recording a footprint — the harness's own traffic. */
void mem_poke(uint32_t addr, uint8_t v);
uint8_t mem_peek(uint32_t addr);
void mem_fill(uint32_t addr, uint32_t len, uint64_t seed);

/* Footprint recording, switched off while the harness sets up. */
void mem_record_begin(void);
void mem_record_end(void);
bool mem_record_overflowed(void);
const access_t *mem_accesses(size_t *n);

/* Snapshot/diff of the test window, for the `M` response lines. */
void mem_snapshot(uint32_t base, uint32_t size);
/* Calls back for each maximal run that differs from the snapshot. */
void mem_diff(void (*emit)(uint32_t addr, const uint8_t *bytes, uint32_t len));

/* The deterministic fill stream, shared bit-for-bit with the generator
 * (generator/core/state.py: fill_stream). */
uint64_t fill_next(uint64_t *state);

/* --- state -------------------------------------------------------------- */

/* One architected element: its flat name and its width in bits. */
typedef struct {
  const char *name;
  uint16_t bits;
} element_t;

extern const element_t ELEMENTS[];
extern const size_t N_ELEMENTS;

/* Reads/writes one element by flat name.  Returns false if unknown. */
bool state_get(const char *name, uint64_t out[2]);
bool state_set(const char *name, const uint64_t in[2]);

/* Whether an element exists on the currently reset machine.  A 68000 has
 * no VBR and no FPU; reading one back would report zeros that no vector
 * should be comparing against. */
bool state_present(const char *name);

void state_snapshot(uint64_t (*buf)[2]);

#endif /* M68K_HARNESS_H */
