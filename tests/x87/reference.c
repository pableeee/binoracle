/* Reference x87 results, computed on the host FPU. See test_x87_fidelity.py.
 *
 * The comparison that matters is emulator-vs-silicon, NOT emulator-vs-double:
 * x87 computes at 80-bit extended precision internally, so a result differing
 * from the same expression in IEEE doubles is x87 being x87, not evidence of
 * an emulator bug. Results are stored with FSTP m80 (10 bytes, full internal
 * precision) so no output rounding can mask a disagreement.
 *
 * stdin : n (u32), then n * 3 doubles (a, b, c)
 * stdout: per case, NVAL * 10 bytes of results, then (NVAL + NFLAG) u16
 *         status words.
 */
#include <stdio.h>
#include <stdint.h>
#include <string.h>

#define NVAL 14
#define NFLAG 5

static void run_case(double a, double b, double c,
                     unsigned char out[NVAL][10], uint16_t sw[NVAL + NFLAG])
{
    long double r;
    uint16_t s;
    int i = 0, j = 0;

/* Every block is FNINIT-prefixed so a case cannot inherit FPU stack depth
 * from its predecessor -- the same hazard gaps.md records as U5. */
#define VAL(asmstr)                                                          \
    do {                                                                     \
        __asm__ __volatile__("fninit\n\t" asmstr "\n\tfnstsw %1\n\t"         \
                             "fstpt %0"                                      \
                             : "=m"(r), "=m"(s)                              \
                             : "m"(a), "m"(b), "m"(c)                        \
                             : "st", "st(1)", "st(2)", "memory");            \
        memcpy(out[i++], &r, 10);                                            \
        sw[j++] = s;                                                         \
    } while (0)

#define FLAG(asmstr)                                                         \
    do {                                                                     \
        __asm__ __volatile__("fninit\n\t" asmstr "\n\tfnstsw %0"             \
                             : "=m"(s) : "m"(a), "m"(b), "m"(c)              \
                             : "st", "st(1)", "st(2)", "memory");            \
        sw[j++] = s;                                                         \
    } while (0)

    VAL("fldl %2\n\tfaddl %3");                     /*  0 fadd          */
    VAL("fldl %2\n\tfsubl %3");                     /*  1 fsub          */
    VAL("fldl %2\n\tfmull %3");                     /*  2 fmul          */
    VAL("fldl %2\n\tfdivl %3");                     /*  3 fdiv          */
    VAL("fldl %2\n\tfsqrt");                        /*  4 fsqrt         */
    VAL("fldl %2\n\tfsin");                         /*  5 fsin          */
    VAL("fldl %2\n\tfcos");                         /*  6 fcos          */
    VAL("fldl %3\n\tfldl %2\n\tfpatan");            /*  7 fpatan        */
    VAL("fldl %3\n\tfldl %2\n\tfyl2x");             /*  8 fyl2x         */
    VAL("fldl %2\n\tf2xm1");                        /*  9 f2xm1         */
    VAL("fldl %2\n\tfmull %3\n\tfaddl %4");         /* 10 80-bit chain  */
    VAL("fldl %3\n\tfldl %2\n\tfprem");             /* 11 fprem         */
    VAL("fldl %2\n\tfldl %3\n\tfscale");            /* 12 fscale        */
    VAL("fldl %2\n\tfrndint");                      /* 13 frndint       */

    FLAG("fldl %1\n\tfcoml %2");                    /*  0 fcom          */
    FLAG("fldl %2\n\tfldl %1\n\tfucompp");          /*  1 fucompp       */
    FLAG("fldl %1\n\tftst");                        /*  2 ftst          */
    FLAG("fldl %1\n\tfxam");                        /*  3 fxam          */
    FLAG("fldl %2\n\tfldl %1\n\tfcompp");           /*  4 fcompp        */
#undef VAL
#undef FLAG
}

int main(void)
{
    uint32_t n;
    if (fread(&n, 4, 1, stdin) != 1)
        return 1;
    for (uint32_t k = 0; k < n; k++) {
        double abc[3];
        unsigned char out[NVAL][10];
        uint16_t sw[NVAL + NFLAG];
        if (fread(abc, 8, 3, stdin) != 3)
            return 1;
        memset(out, 0, sizeof out);
        memset(sw, 0, sizeof sw);
        run_case(abc[0], abc[1], abc[2], out, sw);
        fwrite(out, 1, sizeof out, stdout);
        fwrite(sw, 2, NVAL + NFLAG, stdout);
    }
    return 0;
}
