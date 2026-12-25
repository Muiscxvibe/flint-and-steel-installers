/* ps4plugins: loads GoldHEN-style PS4 plugins (.prx) into PS4 backward-compat
   processes on a jailbroken PS5 (kstuff + elfldr).  Config: /data/GoldHEN/plugins.ini
   (same format as GoldHEN on PS4).  Log: /data/ps5-plugin-port/loader.log and klog. */
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/sysctl.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <sys/user.h>
#include <ps5/kernel.h>
#include <ps5/klog.h>
#include <ps5/nid.h>
#include "pt.h"

#define LOG_PATH "/data/ps5-plugin-port/loader.log"
#define CONF_PATH "/data/GoldHEN/plugins.ini"
#define MAX_PLUGINS 16
#define MAX_DONE 256

typedef struct app_info {
  uint32_t app_id;
  uint64_t unknown1;
  uint32_t app_type;
  char title_id[10];
  char unknown2[0x3c];
} app_info_t;
int sceKernelGetAppInfo(pid_t pid, app_info_t *info);

void logf_(const char *fmt, ...) {
  char line[512];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(line, sizeof line, fmt, ap);
  va_end(ap);
  klog_printf("[ps4plugins] %s\n", line);
  FILE *f = fopen(LOG_PATH, "a");
  if (f) {
    time_t t = time(NULL);
    fprintf(f, "%ld %s\n", (long)t, line);
    fclose(f);
  }
}

static int read_file(const char *path, char **out) {
  FILE *f = fopen(path, "rb");
  if (!f) return -1;
  fseek(f, 0, SEEK_END);
  long n = ftell(f);
  fseek(f, 0, SEEK_SET);
  char *b = malloc(n + 1);
  if (!b || fread(b, 1, n, f) != (size_t)n) { fclose(f); free(b); return -1; }
  b[n] = 0;
  fclose(f);
  *out = b;
  return 0;
}

/* GoldHEN plugins.ini: lines before any section or in [default] apply to every
   title; [CUSAxxxxx] sections apply to that title. Entries are "path" or "path=true|false". */
static int load_config(const char *title, char plugins[MAX_PLUGINS][256]) {
  char *buf;
  int n = 0;
  if (read_file(CONF_PATH, &buf)) return 0;
  int active = 1; /* global until first section */
  for (char *line = strtok(buf, "\r\n"); line; line = strtok(NULL, "\r\n")) {
    while (*line == ' ' || *line == '\t') line++;
    if (!*line || *line == ';' || *line == '#') continue;
    if (*line == '[') {
      char *e = strchr(line, ']');
      if (!e) continue;
      *e = 0;
      active = !strcasecmp(line + 1, "default") || !strcmp(line + 1, title);
      continue;
    }
    if (!active) continue;
    char *eq = strrchr(line, '=');
    int enabled = 1;
    if (eq) {
      char *v = eq + 1;
      if (!strncasecmp(v, "false", 5) || *v == '0') enabled = 0;
      *eq = 0;
    }
    size_t l = strlen(line);
    while (l && (line[l - 1] == ' ' || line[l - 1] == '\t')) line[--l] = 0;
    if (!enabled || line[0] != '/' || n >= MAX_PLUGINS) continue;
    int dup = 0;
    for (int i = 0; i < n; i++) if (!strcmp(plugins[i], line)) dup = 1;
    if (dup) continue;
    snprintf(plugins[n++], 256, "%s", line);
  }
  free(buf);
  return n;
}


/* ---- kernel dynlib walking (structs copied from ps5-payload-dev/sdk crt/kernel.h, GPLv3) ---- */
typedef struct dynlib_dynsec {
  struct {
    unsigned long le_next;
    unsigned long le_prev;
  } list_entry;

  unsigned long sysvec;
  unsigned int refcount;
  unsigned long size;

  unsigned long symtab;
  unsigned long symtabsize;

  unsigned long strtab;
  unsigned long strtabsize;

  unsigned long pltrela;
  unsigned long pltrelasize;

  unsigned long rela;
  unsigned long relasize;

  unsigned long hash;
  unsigned long hashsize;

  unsigned long dynamic;
  unsigned long dynamicsize;

  unsigned long sce_comment;
  unsigned long sce_commentsize;

  unsigned long sce_dynlib;
  unsigned long sce_dynlibsize;

  unsigned long unknown1;     // execpath?
  unsigned long unknown1size;

  unsigned long buckets;
  unsigned long bucketssize;
  unsigned int nbuckets;

  unsigned long chains;
  unsigned long chainssize;
  unsigned int nchains;

  unsigned long unknown2[7];
} dynlib_dynsec_t;


/**
 * an ELF loaded in kernel memory.
 **/
typedef struct dynlib_obj {
  unsigned long next;
  unsigned long path;
  unsigned long unknown0[2];
  unsigned int refcount;
  unsigned long handle;

  unsigned long mapbase;
  unsigned long mapsize;
  unsigned long textsize;

  unsigned long database;
  unsigned long datasize;

  unsigned long unknown1;
  unsigned long unknown1size;

  unsigned long entry;
  unsigned long unknown2;
  unsigned long vaddrbase;

  unsigned int tlsindex;
  unsigned long tlsinit;
  unsigned long tlsinitsize;
  unsigned long tlssize;
  unsigned long  tlsoffset;
  unsigned long tlsalign;

  unsigned long pltgot;

  unsigned long unknown3[6];

  unsigned long init;
  unsigned long fini;

  unsigned long eh_frame_hdr;
  unsigned long eh_frame_hdr_size;

  unsigned long eh_frame;
  unsigned long eh_frame_size;

  int status;
  int flags;

  unsigned long unknown4[5];
  unsigned long dynsec;
  unsigned long unknown5[6]; //fingerprint?
} dynlib_obj_t;

#include <elf.h>
/* Look up a symbol by plain name (OpenOrbis/GoldHEN plugins export plain names) or NID in a
   module of the target process, via the kernel's dynlib object list. */
static unsigned long find_symbol(pid_t pid, unsigned long handle, const char *name) {
  unsigned long kproc = kernel_get_proc(pid), kaddr = 0;
  dynlib_obj_t obj;
  if (!kproc || kernel_copyout(kproc + 0x3e8, &kaddr, sizeof kaddr) < 0) return 0;
  for (;;) {
    if (kernel_copyout(kaddr, &kaddr, sizeof kaddr) < 0 || !kaddr) return 0;
    if (kernel_copyout(kaddr, &obj, sizeof obj) < 0) return 0;
    if (obj.handle == handle) break;
  }
  dynlib_dynsec_t ds;
  if (kernel_copyout(obj.dynsec, &ds, sizeof ds) < 0) return 0;
  char *symtab = malloc(ds.symtabsize + ds.strtabsize + 8);
  if (!symtab) return 0;
  char *strtab = symtab + ds.symtabsize;
  unsigned long res = 0;
  if (kernel_copyout(ds.symtab, symtab, ds.symtabsize) >= 0 &&
      kernel_copyout(ds.strtab, strtab, ds.strtabsize) >= 0) {
    char nid[16];
    nid_encode(name, nid);
    size_t nl = strlen(nid);
    for (unsigned long i = 0; i < ds.symtabsize / sizeof(Elf64_Sym); i++) {
      Elf64_Sym *sym = (Elf64_Sym *)(symtab + sizeof(Elf64_Sym) * i);
      if (!sym->st_value || sym->st_name >= ds.strtabsize) continue;
      const char *n = strtab + sym->st_name;
      if (!strncmp(n, nid, nl) && (n[nl] == 0 || n[nl] == '#')) { res = obj.mapbase + sym->st_value; break; }
    }
  }
  free(symtab);
  return res;
}

static int inject_one(pid_t pid, const char *path, int call_load) {
  intptr_t lsm = kernel_dynlib_dlsym(pid, 0x2001, "sceKernelLoadStartModule");
  if (!lsm) { logf_("pid %d: cannot resolve sceKernelLoadStartModule", pid); return -1; }
  intptr_t scratch = pt_scratch(pid);
  if (!scratch) return -2;
  size_t pl = strlen(path) + 1;
  if (pt_copyin(pid, path, scratch, pl)) { logf_("pid %d: copyin failed", pid); return -3; }
  uint64_t rv = 0;
  int r = pt_call_trap(pid, lsm, &rv, 60000, scratch, 0, 0, 0, 0, 0);
  if (r) { logf_("pid %d: LoadStartModule(%s) call failed r=%d", pid, path, r); return -4; }
  int32_t handle = (int32_t)rv;
  logf_("pid %d: sceKernelLoadStartModule(%s) = %d (0x%x)", pid, path, handle, (unsigned)handle);
  if (handle <= 0) return -5;
  /* resolve and call plugin_load(argc, argv) like GoldHEN does */
  uint64_t fn = find_symbol(pid, (unsigned long)handle, "plugin_load");
  logf_("pid %d: plugin_load at %lx (mapbase %lx)", pid, (long)fn, (long)kernel_dynlib_mapbase_addr(pid, handle));
  if (!fn || !call_load) return 0; /* no plugin_load export: module_start already ran */
  r = pt_call_trap(pid, (intptr_t)fn, &rv, 60000, 0, 0, 0, 0, 0, 0);
  logf_("pid %d: plugin_load() r=%d ret=%d", pid, r, (int)rv);
  return 0;
}

/* Optional per-title tuning in /data/ps5-plugin-port/titles.ini:
   [CUSAxxxxx]
   after_module=Il2CppUserAssemblies.prx   ; inject only after the game loaded this module
   settle_ms=2000                          ; ... and its module list was stable for this long */
static void load_title_opts(const char *title, char *after, size_t alen, int *settle) {
  char *buf;
  after[0] = 0;
  *settle = 2000;
  if (read_file("/data/ps5-plugin-port/titles.ini", &buf)) return;
  int active = 0;
  for (char *line = strtok(buf, "\r\n"); line; line = strtok(NULL, "\r\n")) {
    while (*line == ' ' || *line == '\t') line++;
    if (*line == '[') { char *e = strchr(line, ']'); if (e) { *e = 0; active = !strcmp(line + 1, title); } continue; }
    if (!active) continue;
    if (!strncmp(line, "after_module=", 13)) snprintf(after, alen, "%s", line + 13);
    else if (!strncmp(line, "settle_ms=", 10)) *settle = atoi(line + 10);
  }
  free(buf);
}

static int module_count(pid_t pid) {
  int cnt = 0;
  for (unsigned k = 0; k < 0x200; k++) if (kernel_dynlib_mapbase_addr(pid, k)) cnt++;
  return cnt;
}

static int handle_process(pid_t pid, const char *title, int early) {
  char after[64];
  int settle;
  load_title_opts(title, after, sizeof after, &settle);
  if (after[0]) {
    /* late-style injection once the named module is loaded and the module list has settled */
    unsigned mh = 0;
    for (int i = 0; i < 6000 && kernel_dynlib_handle(pid, after, &mh); i++) usleep(10000);
    if (!mh) { logf_("pid %d: module %s never loaded", pid, after); return -1; }
    int last = -1, stable_ms = 0;
    while (stable_ms < settle) {
      int c = module_count(pid);
      if (c == last) stable_ms += 50; else { stable_ms = 0; last = c; }
      usleep(50000);
    }
    logf_("pid %d %s: module %s loaded, list settled (%d modules)", pid, title, after, last);
    early = 0;
  }
  char plugins[MAX_PLUGINS][256];
  int n = load_config(title, plugins);
  if (!n) { logf_("pid %d %s: no plugins configured", pid, title); return 0; }
  struct timespec t0;
  clock_gettime(CLOCK_MONOTONIC, &t0);
  if (early) {
    /* Stop at the eboot entry point: libkernel and all linked libs are initialised, the game has not run yet. */
    unsigned long entry = 0;
    unsigned h = 0;
    for (int i = 0; i < 4000; i++) {
      entry = kernel_dynlib_entry_addr(pid, 0);
      if (entry && !kernel_dynlib_handle(pid, "libkernel.sprx", &h)) break;
      usleep(2000);
    }
    if (!entry || !h) { logf_("pid %d: no entry/libkernel (entry=%lx h=%x)", pid, entry, h); return -1; }
    int ar = -1;
    for (int i = 0; i < 50 && ar; i++) { ar = pt_attach(pid); if (ar) usleep(10000); }
    if (ar) { logf_("pid %d: early attach failed errno=%d", pid, errno); return -2; }
    int rr = pt_run_to(pid, (intptr_t)entry, 20000);
    struct timespec t1;
    clock_gettime(CLOCK_MONOTONIC, &t1);
    logf_("pid %d %s: run-to-entry(%lx) rc=%d after %ld ms", pid, title, entry, rr,
          (t1.tv_sec - t0.tv_sec) * 1000 + (t1.tv_nsec - t0.tv_nsec) / 1000000);
    if (rr) { pt_detach(pid, 0); return -3; }
  } else {
    unsigned h = 0;
    for (int i = 0; i < 3000; i++) {
      if (!kernel_dynlib_handle(pid, "libkernel.sprx", &h)) break;
      usleep(10000);
    }
    if (!h) { logf_("pid %d: libkernel never appeared", pid); return -1; }
    logf_("pid %d %s: late attach", pid, title);
    if (pt_attach(pid)) { logf_("pid %d: ptrace attach failed errno=%d", pid, errno); return -2; }
  }
  int mode = 2;
  { FILE *df = fopen("/data/ps5-plugin-port/mode.txt", "r"); if (df) { fscanf(df, "%d", &mode); fclose(df); } }
  logf_("pid %d: debug mode %d", pid, mode);
  if (mode >= 1) for (int i = 0; i < n; i++) inject_one(pid, plugins[i], mode >= 2);
  if (mode == 3) {
    /* debug: stay attached and report faults */
    for (int k = 0; k < 40; k++) {
      pt_continue(pid, 0);
      int status = 0;
      pid_t w;
      int waited = 0;
      while ((w = waitpid(pid, &status, WNOHANG)) == 0 && waited++ < 60000) usleep(1000);
      if (w != pid) { logf_("pid %d: wait ended w=%d", pid, (int)w); break; }
      if (!WIFSTOPPED(status)) { logf_("pid %d: exited status=%x", pid, status); break; }
      int sg = WSTOPSIG(status);
      struct reg r;
      pt_getregs(pid, &r);
      logf_("pid %d: STOP sig=%d rip=%lx rsp=%lx rax=%lx rbx=%lx rcx=%lx rdx=%lx rsi=%lx rdi=%lx r8=%lx r9=%lx r10=%lx r11=%lx r12=%lx r13=%lx r14=%lx r15=%lx rbp=%lx trapno=%x err=%x",
            pid, sg, (long)r.r_rip, (long)r.r_rsp, (long)r.r_rax, (long)r.r_rbx, (long)r.r_rcx, (long)r.r_rdx, (long)r.r_rsi, (long)r.r_rdi,
            (long)r.r_r8, (long)r.r_r9, (long)r.r_r10, (long)r.r_r11, (long)r.r_r12, (long)r.r_r13, (long)r.r_r14, (long)r.r_r15, (long)r.r_rbp, (unsigned)r.r_trapno, (unsigned)r.r_err);
      unsigned char code[32] = {0};
      pt_copyout(pid, r.r_rip - 8, code, 32);
      char hex[100] = {0};
      for (int q = 0; q < 32; q++) sprintf(hex + q * 2, "%02x", code[q]);
      logf_("pid %d: code@rip-8: %s", pid, hex);
      uint64_t stk[24] = {0};
      pt_copyout(pid, r.r_rsp, stk, sizeof stk);
      for (int q = 0; q < 24; q += 4) logf_("stack+%x: %lx %lx %lx %lx", q * 8, (long)stk[q], (long)stk[q+1], (long)stk[q+2], (long)stk[q+3]);
      if (sg == SIGSEGV || sg == SIGBUS || sg == SIGILL || sg == SIGSYS) { pt_continue(pid, sg); usleep(200000); break; }
      if (sg == SIGSTOP || sg == SIGTRAP) continue;
      pt_continue(pid, sg);
    }
  }
  if (mode == 3) { /* leave */ }
  else if (pt_detach(pid, 0)) logf_("pid %d: detach failed errno=%d", pid, errno);
  else logf_("pid %d: detached, game resumed", pid);
  return 0;
}

int main(void) {
  mkdir("/data/ps5-plugin-port", 0777);
  /* single instance: hold a loopback port for the lifetime of the daemon */
  int lock = socket(AF_INET, SOCK_STREAM, 0);
  struct sockaddr_in la = {.sin_len = sizeof la, .sin_family = AF_INET, .sin_port = htons(9023),
                           .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
  if (bind(lock, (struct sockaddr *)&la, sizeof la) || listen(lock, 1)) {
    logf_("another ps4plugins daemon holds port 9023, exiting");
    return 0;
  }
  logf_("ps4plugins daemon starting (pid %d)", getpid());
  int first_scan = 1;
  pid_t done[MAX_DONE];
  int ndone = 0;
  for (;;) {
    if (!access("/data/ps5-plugin-port/stop", F_OK)) {
      unlink("/data/ps5-plugin-port/stop");
      logf_("stop file found, exiting");
      return 0;
    }
    int mib[4] = {CTL_KERN, KERN_PROC, KERN_PROC_PROC, 0};
    size_t sz = 0;
    if (!sysctl(mib, 4, NULL, &sz, NULL, 0)) {
      sz += 16384;
      char *buf = malloc(sz);
      if (buf && !sysctl(mib, 4, buf, &sz, NULL, 0)) {
        /* forget finished processes so pid reuse works */
        for (int i = 0; i < ndone;) {
          int alive = 0;
          for (char *q = buf; q < buf + sz;) {
            struct kinfo_proc *k = (struct kinfo_proc *)q;
            if (!k->ki_structsize) break;
            if (k->ki_pid == done[i] && !strcmp(k->ki_comm, "eboot.bin")) { alive = 1; break; }
            q += k->ki_structsize;
          }
          if (alive) i++; else done[i] = done[--ndone];
        }
        for (char *p = buf; p < buf + sz;) {
          struct kinfo_proc *ki = (struct kinfo_proc *)p;
          if (!ki->ki_structsize) break;
          p += ki->ki_structsize;
          if (strcmp(ki->ki_comm, "eboot.bin")) continue;
          pid_t pid = ki->ki_pid;
          int seen = 0;
          for (int i = 0; i < ndone; i++) if (done[i] == pid) seen = 1;
          if (seen) continue;
          union { app_info_t ai; char raw[256]; } u;
          memset(&u, 0, sizeof u);
          if (sceKernelGetAppInfo(pid, &u.ai) || strncmp(u.raw + 16, "CUSA", 4)) continue;
          char title[11];
          memcpy(title, u.raw + 16, 10);
          title[10] = 0;
          if (ndone < MAX_DONE) done[ndone++] = pid;
          {
            /* young process (started after the daemon saw it) => stop at entry */
            struct timeval now;
            gettimeofday(&now, NULL);
            long age = (long)(now.tv_sec - ki->ki_start.tv_sec);
            int early = first_scan ? 0 : 1;
            logf_("pid %d %s seen, age=%lds early=%d", pid, title, age, early);
            handle_process(pid, title, early);
          }
        }
      }
      free(buf);
    }
    first_scan = 0;
    usleep(50000);
  }
  return 0;
}
