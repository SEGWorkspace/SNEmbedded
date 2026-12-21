"""Generate a synthetic AUTOSAR-style C project for scale tests: N source files in nested module folders.

    python tools/gen_large_project.py /tmp/p1000 1000
    python -m proanaly analyze /tmp/p1000 -o /tmp/p1000_report
"""
import os, random, sys
random.seed(1)
root = sys.argv[1]; N = int(sys.argv[2])
mods = 20; subs = 5; per = N // (mods*subs)
os.makedirs(f"{root}/include/common", exist_ok=True)
open(f"{root}/include/common/Std_Types.h","w").write("""#ifndef STD_TYPES_H
#define STD_TYPES_H
typedef unsigned char uint8; typedef unsigned short uint16; typedef unsigned int uint32; typedef signed int sint32;
typedef uint8 Std_ReturnType;
#define E_OK 0u
#define E_NOT_OK 1u
#endif
""")
names = []
for m in range(mods):
    for s in range(subs):
        for k in range(per):
            names.append((m, s, k))
for idx, (m, s, k) in enumerate(names):
    d = f"{root}/modules/mod{m:02d}/sub{s}/part{k%2}"
    os.makedirs(d + "/inc", exist_ok=True); os.makedirs(d + "/src", exist_ok=True)
    base = f"M{m:02d}S{s}F{k:02d}"
    h = f"{d}/inc/{base}.h"
    open(h, "w").write(f"""#ifndef {base}_H
#define {base}_H
#include "Std_Types.h"
#define {base}_LEN {8 + idx % 24}u
extern uint32 {base}_g_counter;
extern uint8 {base}_g_buf[{base}_LEN];
void {base}_Init(void);
void {base}_MainFunction(void);
Std_ReturnType {base}_Process(const uint8 *data, uint16 len);
uint32 {base}_Get(uint8 i);
#endif
""")
    callee = names[(idx + 1) % len(names)]
    cb = f"M{callee[0]:02d}S{callee[1]}F{callee[2]:02d}"
    body = [f'#include "{base}.h"', f'#include "{cb}.h"', "",
            f"uint32 {base}_g_counter;", f"uint8 {base}_g_buf[{base}_LEN];",
            f"static uint16 s_hist[16];", f"static uint8 s_state = 0u;", "",
            f"void {base}_Init(void)", "{", "    uint8 i;",
            f"    for (i = 0u; i < {base}_LEN; i++) {{ {base}_g_buf[i] = 0u; }}",
            "    s_state = 1u;", "}", ""]
    for j in range(8):
        body += [f"static uint32 {base}_Helper{j}(uint32 x, uint8 n)", "{",
                 "    uint32 acc = 0u;", "    uint8 k;",
                 "    for (k = 0u; k < n; k++)", "    {",
                 "        if ((x & (1u << (k & 31u))) != 0u) { acc += k; } else { acc ^= x; }",
                 f"        s_hist[k & 15u]++;",
                 "    }", "    switch (x % 4u) { case 0u: acc++; break; case 1u: acc--; break; default: break; }",
                 "    return acc;", "}", ""]
    body += [f"Std_ReturnType {base}_Process(const uint8 *data, uint16 len)", "{",
             "    uint16 i;", "    Std_ReturnType ret = E_NOT_OK;",
             "    if ((data != 0) && (len <= " + f"{base}_LEN))", "    {",
             f"        for (i = 0u; i < len; i++) {{ {base}_g_buf[i] = data[i]; }}",
             "        ret = E_OK;", "    }",
             (f"    {base}_g_buf[len] = 0u;" if idx % 50 == 0 else "    (void)len;"),
             "    return ret;", "}", "",
             f"uint32 {base}_Get(uint8 i)", "{", f"    return {base}_g_buf[i % {base}_LEN];", "}", "",
             f"void {base}_MainFunction(void)", "{",
             f"    uint32 v = {base}_Helper0({base}_g_counter, 8u) + {base}_Helper1(3u, 4u) + {base}_Helper2(1u, 2u)"
             f" + {base}_Helper3(1u, 2u) + {base}_Helper4(1u, 2u) + {base}_Helper5(1u, 2u) + {base}_Helper6(1u, 2u) + {base}_Helper7(1u, 2u);",
             f"    {base}_g_counter += v;",
             f"    (void){cb}_Process({base}_g_buf, {base}_LEN);",
             f"    {cb}_g_counter++;", "}"]
    open(f"{d}/src/{base}.c", "w").write("\n".join(body) + "\n")
print(len(names))
