/* Derived from ps5-payload-dev/elfldr pt.c, Copyright (C) 2024 John Tornblom, GPLv3. */
#include <errno.h>
#include <signal.h>
#include <string.h>
#include <stdio.h>
#include <unistd.h>
#include <sys/ptrace.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <sys/mman.h>
#include <ps5/kernel.h>
#include "pt.h"

extern void logf_(const char *fmt, ...);
#define TRAP_ADDR 0x00000000deadb000UL

static int sys_ptrace(int request, pid_t pid, caddr_t addr, int data) {
  pid_t mypid = getpid();
  uint64_t authid;
  int ret;
  if (!(authid = kernel_get_ucred_authid(mypid))) return -1;
  if (kernel_set_ucred_authid(mypid, 0x4800000000010003l)) return -1;
  ret = (int)syscall(SYS_ptrace, request, pid, addr, data);
  if (kernel_set_ucred_authid(mypid, authid)) return -1;
  return ret;
}

intptr_t pt_resolve(pid_t pid, const char *nid) {
  intptr_t addr;
  if ((addr = kernel_dynlib_resolve(pid, 0x1, nid))) return addr;
  return kernel_dynlib_resolve(pid, 0x2001, nid);
}

int pt_attach(pid_t pid) {
  if (sys_ptrace(PT_ATTACH, pid, 0, 0) == -1) return -1;
  if (waitpid(pid, 0, 0) == -1) return -1;
  return 0;
}

int pt_detach(pid_t pid, int sig) {
  return sys_ptrace(PT_DETACH, pid, 0, sig) == -1 ? -1 : 0;
}

int pt_continue(pid_t pid, int sig) {
  return sys_ptrace(PT_CONTINUE, pid, (caddr_t)1, sig) == -1 ? -1 : 0;
}

int pt_getregs(pid_t pid, struct reg *r) { return sys_ptrace(PT_GETREGS, pid, (caddr_t)r, 0); }
int pt_setregs(pid_t pid, const struct reg *r) { return sys_ptrace(PT_SETREGS, pid, (caddr_t)r, 0); }

int pt_copyin(pid_t pid, const void *buf, intptr_t addr, size_t len) {
  struct ptrace_io_desc iod = {.piod_op = PIOD_WRITE_D, .piod_offs = (void *)addr,
                               .piod_addr = (void *)buf, .piod_len = len};
  return sys_ptrace(PT_IO, pid, (caddr_t)&iod, 0);
}

int pt_copyout(pid_t pid, intptr_t addr, void *buf, size_t len) {
  struct ptrace_io_desc iod = {.piod_op = PIOD_READ_D, .piod_offs = (void *)addr,
                               .piod_addr = buf, .piod_len = len};
  return sys_ptrace(PT_IO, pid, (caddr_t)&iod, 0);
}

intptr_t pt_scratch(pid_t pid) {
  struct reg r;
  if (pt_getregs(pid, &r)) return 0;
  /* below the red zone; the call frame lives below this area */
  return (intptr_t)((r.r_rsp - 0x3000) & ~0xfUL);
}

/* Find a `jmp $` (eb fe) inside libkernel text: the call returns there and spins until we notice. */
static intptr_t find_spin_gadget(pid_t pid) {
  static pid_t cached_pid;
  static intptr_t cached;
  if (cached_pid == pid && cached) return cached;
  static const unsigned handles[] = {0x2001, 0x1, 0x2, 0x14, 0x11};
  static unsigned char buf[0x1000];
  for (unsigned hi = 0; hi < sizeof handles / sizeof handles[0]; hi++) {
    unsigned long base = kernel_dynlib_mapbase_addr(pid, handles[hi]);
    if (!base) continue;
    for (unsigned long off = 0; off < 0x100000; off += 0x1000) {
      if (pt_copyout(pid, base + off, buf, sizeof buf)) continue;
      for (size_t i = 0; i + 1 < sizeof buf; i++) {
        if (buf[i] == 0xeb && buf[i + 1] == 0xfe) {
          int prot = kernel_get_vmem_protection(pid, base + off + i, 1);
          if (prot < 0 || !(prot & PROT_EXEC)) continue;
          cached_pid = pid;
          cached = base + off + i;
          logf_("spin gadget at %lx (module handle %x)", (long)cached, handles[hi]);
          return cached;
        }
      }
    }
  }
  return 0;
}

/* Run fn(args) in the stopped process. The callee returns into a `jmp $` gadget; completion is detected by
   periodically SIGSTOP-ing the process and checking rip. (A fault/int3 return trap does not work: callees such as
   the LCE plugin install their own SIGSEGV/SIGTRAP handlers, which then see our trap.) */
int pt_call_trap(pid_t pid, intptr_t addr, uint64_t *ret, int timeout_ms,
                 uint64_t a1, uint64_t a2, uint64_t a3, uint64_t a4,
                 uint64_t a5, uint64_t a6) {
  struct reg bak, r;
  intptr_t gadget = find_spin_gadget(pid);
  if (!gadget) return -11;
  if (pt_getregs(pid, &bak)) return -1;
  r = bak;
  uint64_t sp = ((bak.r_rsp - 0x4000) & ~0xfUL) - 8;
  uint64_t trap = (uint64_t)gadget;
  if (pt_copyin(pid, &trap, sp, 8)) return -2;
  r.r_rip = addr;
  r.r_rsp = sp;
  r.r_rax = 0;
  r.r_rdi = a1; r.r_rsi = a2; r.r_rdx = a3; r.r_rcx = a4; r.r_r8 = a5; r.r_r9 = a6;
  if (pt_setregs(pid, &r)) return -3;
  int sig = 0;
  int elapsed = 0;
  for (;;) {
    if (pt_continue(pid, sig)) return -4;
    sig = 0;
    for (;;) {
      usleep(2000);
      elapsed += 2;
      if (elapsed > timeout_ms) return -6;
      if (kill(pid, SIGSTOP)) return -12;
      int status = 0;
      pid_t w = waitpid(pid, &status, 0);
      if (w < 0) return -5;
      if (WIFEXITED(status) || WIFSIGNALED(status)) return -7;
      if (!WIFSTOPPED(status)) return -8;
      int s = WSTOPSIG(status);
      struct reg cur;
      if (pt_getregs(pid, &cur)) return -9;
      if (s != SIGSTOP) logf_("  pt_call stop sig=%d rip=%lx", s, (long)cur.r_rip);
      if (cur.r_rip == (uint64_t)gadget) {
        if (ret) *ret = cur.r_rax;
        if (pt_setregs(pid, &bak)) return -10;
        return 0;
      }
      if (s != SIGSTOP && s != SIGTRAP) sig = s;
      break; /* resume (passing any real signal on) and poll again */
    }
  }
}

/* Run the (attached, stopped) process until it executes the instruction at addr,
   leaving it stopped there with rip == addr. Returns 0 on success. */
int pt_run_to(pid_t pid, intptr_t addr, int timeout_ms) {
  uint8_t orig, cc = 0xcc;
  if (kernel_mprotect(pid, addr & ~0x3fffL, 0x4000, PROT_READ | PROT_WRITE | PROT_EXEC)) return -1;
  if (pt_copyout(pid, addr, &orig, 1)) return -2;
  if (pt_copyin(pid, &cc, addr, 1)) return -3;
  int sig = 0, rc = -4;
  for (int waited = 0;;) {
    if (pt_continue(pid, sig)) { rc = -5; break; }
    sig = 0;
    int status = 0;
    pid_t w;
    while ((w = waitpid(pid, &status, WNOHANG)) == 0) {
      usleep(500);
      if (++waited > timeout_ms * 2) { rc = -6; goto out; }
    }
    if (w < 0) { rc = -7; break; }
    if (!WIFSTOPPED(status)) { rc = -8; break; }
    int s = WSTOPSIG(status);
    struct reg cur;
    if (pt_getregs(pid, &cur)) { rc = -9; break; }
    if (s == SIGTRAP && cur.r_rip == (uint64_t)addr + 1) {
      cur.r_rip = addr;
      if (pt_setregs(pid, &cur)) { rc = -10; break; }
      rc = 0;
      break;
    }
    sig = (s == SIGSTOP || s == SIGTRAP) ? 0 : s;
  }
out:
  pt_copyin(pid, &orig, addr, 1);
  return rc;
}
