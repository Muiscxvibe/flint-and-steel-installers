/* Minimal ptrace helpers derived from ps5-payload-dev/elfldr pt.c (GPLv3). */
#pragma once
#include <stdint.h>
#include <sys/types.h>
#include <machine/reg.h>

int pt_attach(pid_t pid);
int pt_detach(pid_t pid, int sig);
int pt_getregs(pid_t pid, struct reg *r);
int pt_setregs(pid_t pid, const struct reg *r);
int pt_copyin(pid_t pid, const void *buf, intptr_t addr, size_t len);
int pt_copyout(pid_t pid, intptr_t addr, void *buf, size_t len);
intptr_t pt_resolve(pid_t pid, const char *nid);

/* Run a function in the stopped target. Pushes a trap return address and
   continues until the call returns. Scratch memory (below the stack) is at
   *scratch (writable by pt_copyin) when scratch != NULL. */
int pt_call_trap(pid_t pid, intptr_t addr, uint64_t *ret, int timeout_ms,
                 uint64_t a1, uint64_t a2, uint64_t a3, uint64_t a4,
                 uint64_t a5, uint64_t a6);
/* Address of a scratch area in the target stack (valid after pt_attach). */
intptr_t pt_scratch(pid_t pid);

int pt_continue(pid_t pid, int sig);
int pt_run_to(pid_t pid, intptr_t addr, int timeout_ms);
