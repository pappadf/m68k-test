/*
 * state.c — the canonical element vocabulary, and get/set through api.sail.
 *
 * The names and their order are docs/DECISIONS.md §3.  The order is
 * normative twice over: it is the order of the `S` lines a STEP response
 * carries, and it is the order a runner reports "the first differing
 * element" in (spec/RUNNING.md §10), so two runs of one failure name the
 * same element.
 *
 * `sr` comes before the three stack pointers on purpose.  Writing SR can
 * change which of USP/ISP/MSP register A7 aliases (model/state.sail), so a
 * harness that applied the stack pointers first would have them swapped
 * out from under it.  The command buffer applies SETs in this order for
 * exactly that reason (main.c), not in the order they arrived.
 */

#include <stdio.h>
#include <string.h>

#include "sail.h"
#include "harness.h"
#include "m68k_model.h"

/* What the machine was last reset as; drives state_present(). */
int harness_cpu = 0;   /* 0..4 = 68000/010/020/030/040 */
int harness_fpu = 0;   /* 0 none, 1 68881, 2 68882, 3 040 */

#define SR_T_LSB 14
#define SR_S_BIT 13
#define SR_M_BIT 12
#define SR_I_LSB 8

const element_t ELEMENTS[] = {
  { "pc", 32 },
  { "sr.t", 2 }, { "sr.s", 1 }, { "sr.m", 1 }, { "sr.i", 3 },
  { "sr.x", 1 }, { "sr.n", 1 }, { "sr.z", 1 }, { "sr.v", 1 }, { "sr.c", 1 },
  { "d0", 32 }, { "d1", 32 }, { "d2", 32 }, { "d3", 32 },
  { "d4", 32 }, { "d5", 32 }, { "d6", 32 }, { "d7", 32 },
  { "a0", 32 }, { "a1", 32 }, { "a2", 32 }, { "a3", 32 },
  { "a4", 32 }, { "a5", 32 }, { "a6", 32 },
  { "usp", 32 }, { "isp", 32 }, { "msp", 32 },
  { "vbr", 32 }, { "sfc", 3 }, { "dfc", 3 }, { "cacr", 32 }, { "caar", 32 },
  { "fp0", 80 }, { "fp1", 80 }, { "fp2", 80 }, { "fp3", 80 },
  { "fp4", 80 }, { "fp5", 80 }, { "fp6", 80 }, { "fp7", 80 },
  { "fpcr", 32 }, { "fpsr", 32 }, { "fpiar", 32 },
  { "tc030", 32 }, { "crp030h", 32 }, { "crp030l", 32 },
  { "srp030h", 32 }, { "srp030l", 32 }, { "tt0", 32 }, { "tt1", 32 },
  { "mmusr030", 16 },
  { "tc040", 16 }, { "urp", 32 }, { "srp", 32 },
  { "itt0", 32 }, { "itt1", 32 }, { "dtt0", 32 }, { "dtt1", 32 },
  { "mmusr040", 32 },
  { "pstate", 2 }, { "rsto", 32 },
};

const size_t N_ELEMENTS = sizeof ELEMENTS / sizeof ELEMENTS[0];

/*
 * Which elements the reset machine actually has.  A 68000 has no VBR and
 * no SFC/DFC; a machine with no coprocessor has no FP registers.  Reading
 * one back would report a zero that no vector should be comparing, so the
 * harness omits absent elements from the `S` block entirely rather than
 * pretending they read as zero.
 */
bool state_present(const char *n)
{
  if (!strcmp(n, "sr.m")) return harness_cpu >= 2;
  if (!strcmp(n, "vbr") || !strcmp(n, "sfc") || !strcmp(n, "dfc"))
    return harness_cpu >= 1;
  if (!strcmp(n, "msp")) return harness_cpu >= 2;
  if (!strcmp(n, "cacr")) return harness_cpu >= 2;
  if (!strcmp(n, "caar")) return harness_cpu == 2 || harness_cpu == 3;
  if (!strncmp(n, "fp", 2)) return harness_fpu != 0;
  if (strstr(n, "030") || !strcmp(n, "tt0") || !strcmp(n, "tt1"))
    return harness_cpu == 3;
  if (strstr(n, "040") || !strcmp(n, "urp") || !strcmp(n, "srp")
      || !strncmp(n, "itt", 3) || !strncmp(n, "dtt", 3))
    return harness_cpu == 4;
  return true;
}

static bool sr_field(const char *n, int *lsb, int *width)
{
  if (!strcmp(n, "sr.t")) { *lsb = SR_T_LSB; *width = 2; return true; }
  if (!strcmp(n, "sr.s")) { *lsb = SR_S_BIT; *width = 1; return true; }
  if (!strcmp(n, "sr.m")) { *lsb = SR_M_BIT; *width = 1; return true; }
  if (!strcmp(n, "sr.i")) { *lsb = SR_I_LSB; *width = 3; return true; }
  if (!strcmp(n, "sr.x")) { *lsb = 4; *width = 1; return true; }
  if (!strcmp(n, "sr.n")) { *lsb = 3; *width = 1; return true; }
  if (!strcmp(n, "sr.z")) { *lsb = 2; *width = 1; return true; }
  if (!strcmp(n, "sr.v")) { *lsb = 1; *width = 1; return true; }
  if (!strcmp(n, "sr.c")) { *lsb = 0; *width = 1; return true; }
  return false;
}

/* MOVEC ids and the api's local extensions (model/api.sail). */
static bool ctrl_id(const char *n, uint64_t *id)
{
  static const struct { const char *n; uint64_t id; } tbl[] = {
    { "sfc", 0x0000 }, { "dfc", 0x0001 }, { "cacr", 0x0002 },
    { "tc040", 0x0003 }, { "itt0", 0x0004 }, { "itt1", 0x0005 },
    { "dtt0", 0x0006 }, { "dtt1", 0x0007 },
    { "vbr", 0x0801 }, { "caar", 0x0802 },
    { "mmusr040", 0x0805 }, { "urp", 0x0806 }, { "srp", 0x0807 },
    { "fpcr", 0x1000 }, { "fpsr", 0x1001 }, { "fpiar", 0x1002 },
    { "tc030", 0x1100 }, { "crp030h", 0x1101 }, { "crp030l", 0x1102 },
    { "srp030h", 0x1103 }, { "srp030l", 0x1104 },
    { "tt0", 0x1105 }, { "tt1", 0x1106 }, { "mmusr030", 0x1107 },
  };
  for (size_t i = 0; i < sizeof tbl / sizeof tbl[0]; i++) {
    if (!strcmp(n, tbl[i].n)) { *id = tbl[i].id; return true; }
  }
  return false;
}

bool state_get(const char *n, uint64_t out[2])
{
  int lsb, w;
  uint64_t id;
  out[0] = out[1] = 0;

  if (!strcmp(n, "pc")) { out[0] = zapi_get_pc(UNIT); return true; }
  if (sr_field(n, &lsb, &w)) {
    uint64_t sr = zapi_get_sr(UNIT);
    out[0] = (sr >> lsb) & ((1u << w) - 1u);
    return true;
  }
  if (n[0] == 'd' && n[1] >= '0' && n[1] <= '7' && !n[2]) {
    out[0] = zapi_get_dreg((uint64_t)(n[1] - '0')); return true;
  }
  if (n[0] == 'a' && n[1] >= '0' && n[1] <= '6' && !n[2]) {
    out[0] = zapi_get_areg((uint64_t)(n[1] - '0')); return true;
  }
  if (!strcmp(n, "usp")) { out[0] = zapi_get_usp(UNIT); return true; }
  if (!strcmp(n, "isp")) { out[0] = zapi_get_isp(UNIT); return true; }
  if (!strcmp(n, "msp")) { out[0] = zapi_get_msp(UNIT); return true; }
  if (n[0] == 'f' && n[1] == 'p' && n[2] >= '0' && n[2] <= '7' && !n[3]) {
    uint64_t i = (uint64_t)(n[2] - '0');
    out[1] = zapi_get_fpreg(i, 0) & 0xFFFFu;
    out[0] = (zapi_get_fpreg(i, 1) << 32) | (zapi_get_fpreg(i, 2) & 0xFFFFFFFFu);
    return true;
  }
  if (!strcmp(n, "pstate")) { out[0] = zapi_get_state(UNIT); return true; }
  if (!strcmp(n, "rsto")) { out[0] = zapi_get_reset_out(UNIT); return true; }
  if (ctrl_id(n, &id)) { out[0] = zapi_get_ctrl(id); return true; }
  return false;
}

bool state_set(const char *n, const uint64_t in[2])
{
  int lsb, w;
  uint64_t id;

  if (!strcmp(n, "pc")) { zapi_set_pc(in[0] & 0xFFFFFFFFu); return true; }
  if (sr_field(n, &lsb, &w)) {
    uint64_t sr = zapi_get_sr(UNIT);
    uint64_t mask = ((1u << w) - 1u) << lsb;
    zapi_set_sr((sr & ~mask) | ((in[0] << lsb) & mask));
    return true;
  }
  if (n[0] == 'd' && n[1] >= '0' && n[1] <= '7' && !n[2]) {
    zapi_set_dreg((uint64_t)(n[1] - '0'), in[0] & 0xFFFFFFFFu); return true;
  }
  if (n[0] == 'a' && n[1] >= '0' && n[1] <= '6' && !n[2]) {
    zapi_set_areg((uint64_t)(n[1] - '0'), in[0] & 0xFFFFFFFFu); return true;
  }
  if (!strcmp(n, "usp")) { zapi_set_usp(in[0] & 0xFFFFFFFFu); return true; }
  if (!strcmp(n, "isp")) { zapi_set_isp(in[0] & 0xFFFFFFFFu); return true; }
  if (!strcmp(n, "msp")) { zapi_set_msp(in[0] & 0xFFFFFFFFu); return true; }
  if (n[0] == 'f' && n[1] == 'p' && n[2] >= '0' && n[2] <= '7' && !n[3]) {
    uint64_t i = (uint64_t)(n[2] - '0');
    zapi_set_fpreg(i, 0, in[1] & 0xFFFFu);
    zapi_set_fpreg(i, 1, (in[0] >> 32) & 0xFFFFFFFFu);
    zapi_set_fpreg(i, 2, in[0] & 0xFFFFFFFFu);
    return true;
  }
  /* `pstate` is an OUTPUT: the api has no setter, because "make the
   * processor stopped" is not something a program does — STOP is.  RESET
   * establishes the only input value there is (normal), and a vector that
   * ends stopped or halted says so in `final`. `rsto` is the same shape:
   * a pulse count the RESET instruction increments, clearable and not
   * settable. */
  if (!strcmp(n, "pstate")) return false;
  if (!strcmp(n, "rsto")) {
    if (in[0] != 0) return false;
    zapi_clear_reset_out(UNIT);
    return true;
  }
  if (ctrl_id(n, &id)) { zapi_set_ctrl(id, in[0] & 0xFFFFFFFFu); return true; }
  return false;
}

void state_snapshot(uint64_t (*buf)[2])
{
  for (size_t i = 0; i < N_ELEMENTS; i++) state_get(ELEMENTS[i].name, buf[i]);
}
