/* Force-included into every file of the emulator build (gcc -include). */
#ifndef EMU_HOST_H
#define EMU_HOST_H
#include <stdint.h>
#include <stdlib.h>

char *itoa(int value, char *str, int base);     /* newlib has it, glibc does not */

/* CMSIS for a PC. Defining the guard makes Drivers/CMSIS/Include/cmsis_gcc.h skip its body,
 * whose intrinsics are ARM assembly. These do what they can on a PC: barriers are compiler
 * barriers, the interrupt mask and special registers are plain variables, and the
 * bit-twiddling ones compute their result. The firmware only reaches the stack-pointer ones
 * on its way into the bootloader, which the emulator never takes. */
#define __CMSIS_GCC_H

#define __ASM                    __asm
#define __INLINE                 inline
#define __STATIC_INLINE          static inline
#define __STATIC_FORCEINLINE     __attribute__((always_inline)) static inline
#define __NO_RETURN              __attribute__((__noreturn__))
#define __USED                   __attribute__((used))
#define __WEAK                   __attribute__((weak))
#define __PACKED                 __attribute__((packed, aligned(1)))
#define __PACKED_STRUCT          struct __attribute__((packed, aligned(1)))
#define __PACKED_UNION           union __attribute__((packed, aligned(1)))
#define __ALIGNED(x)             __attribute__((aligned(x)))
#define __RESTRICT               __restrict
#define __COMPILER_BARRIER()     __asm volatile("" ::: "memory")
#define __UNALIGNED_UINT32(x)    (*((uint32_t *)(x)))
#define __UNALIGNED_UINT16_READ(addr)        (*((const uint16_t *)(addr)))
#define __UNALIGNED_UINT16_WRITE(addr, val)  ((void)(*((uint16_t *)(addr)) = (val)))
#define __UNALIGNED_UINT32_READ(addr)        (*((const uint32_t *)(addr)))
#define __UNALIGNED_UINT32_WRITE(addr, val)  ((void)(*((uint32_t *)(addr)) = (val)))

#define __NOP()                  __COMPILER_BARRIER()
#define __WFI()                  __COMPILER_BARRIER()
#define __WFE()                  __COMPILER_BARRIER()
#define __SEV()                  __COMPILER_BARRIER()
#define __ISB()                  __COMPILER_BARRIER()
#define __DSB()                  __COMPILER_BARRIER()
#define __DMB()                  __COMPILER_BARRIER()
#define __BKPT(value)            __builtin_trap()
#define __CLREX()                __COMPILER_BARRIER()

extern uint32_t emuCpuPrimask, emuCpuBasepri, emuCpuFaultmask, emuCpuControl, emuCpuMsp, emuCpuPsp, emuCpuFpscr;
__STATIC_FORCEINLINE void __enable_irq(void)                 { emuCpuPrimask = 0; }
__STATIC_FORCEINLINE void __disable_irq(void)                { emuCpuPrimask = 1; }
__STATIC_FORCEINLINE void __enable_fault_irq(void)           { emuCpuFaultmask = 0; }
__STATIC_FORCEINLINE void __disable_fault_irq(void)          { emuCpuFaultmask = 1; }
__STATIC_FORCEINLINE uint32_t __get_PRIMASK(void)            { return emuCpuPrimask; }
__STATIC_FORCEINLINE void __set_PRIMASK(uint32_t v)          { emuCpuPrimask = v; }
__STATIC_FORCEINLINE uint32_t __get_BASEPRI(void)            { return emuCpuBasepri; }
__STATIC_FORCEINLINE void __set_BASEPRI(uint32_t v)          { emuCpuBasepri = v; }
__STATIC_FORCEINLINE void __set_BASEPRI_MAX(uint32_t v)      { emuCpuBasepri = v; }
__STATIC_FORCEINLINE uint32_t __get_FAULTMASK(void)          { return emuCpuFaultmask; }
__STATIC_FORCEINLINE void __set_FAULTMASK(uint32_t v)        { emuCpuFaultmask = v; }
__STATIC_FORCEINLINE uint32_t __get_CONTROL(void)            { return emuCpuControl; }
__STATIC_FORCEINLINE void __set_CONTROL(uint32_t v)          { emuCpuControl = v; }
__STATIC_FORCEINLINE uint32_t __get_MSP(void)                { return emuCpuMsp; }
__STATIC_FORCEINLINE void __set_MSP(uint32_t v)              { emuCpuMsp = v; }
__STATIC_FORCEINLINE uint32_t __get_PSP(void)                { return emuCpuPsp; }
__STATIC_FORCEINLINE void __set_PSP(uint32_t v)              { emuCpuPsp = v; }
__STATIC_FORCEINLINE uint32_t __get_FPSCR(void)              { return emuCpuFpscr; }
__STATIC_FORCEINLINE void __set_FPSCR(uint32_t v)            { emuCpuFpscr = v; }
__STATIC_FORCEINLINE uint32_t __get_IPSR(void)               { return 0; }   /* thread mode, never in an ISR */
__STATIC_FORCEINLINE uint32_t __get_APSR(void)               { return 0; }
__STATIC_FORCEINLINE uint32_t __get_xPSR(void)               { return 0; }

__STATIC_FORCEINLINE uint32_t __REV(uint32_t v)              { return __builtin_bswap32(v); }
__STATIC_FORCEINLINE uint32_t __REV16(uint32_t v)            { return ((v & 0xFF00FF00u) >> 8) | ((v & 0x00FF00FFu) << 8); }
__STATIC_FORCEINLINE int16_t __REVSH(int16_t v)              { return (int16_t)__builtin_bswap16((uint16_t)v); }
__STATIC_FORCEINLINE uint32_t __ROR(uint32_t v, uint32_t n)  { n %= 32u; return n ? (v >> n) | (v << (32u - n)) : v; }
__STATIC_FORCEINLINE uint8_t __CLZ(uint32_t v)               { return (uint8_t)(v ? __builtin_clz(v) : 32); }
__STATIC_FORCEINLINE uint32_t __RBIT(uint32_t v)
{
	uint32_t r = 0;
	for (int i = 0; i < 32; i++) { r = (r << 1) | (v & 1u); v >>= 1; }
	return r;
}
__STATIC_FORCEINLINE int32_t __SSAT(int32_t v, uint32_t bits)
{
	const int32_t max = (int32_t)((1u << (bits - 1u)) - 1u), min = -1 - max;
	return v > max ? max : v < min ? min : v;
}
__STATIC_FORCEINLINE uint32_t __USAT(int32_t v, uint32_t bits)
{
	const uint32_t max = (1u << bits) - 1u;
	return v < 0 ? 0u : (uint32_t)v > max ? max : (uint32_t)v;
}
__STATIC_FORCEINLINE uint32_t __LDREXW(volatile uint32_t *p)          { return *p; }
__STATIC_FORCEINLINE uint32_t __STREXW(uint32_t v, volatile uint32_t *p) { *p = v; return 0; }
#endif
