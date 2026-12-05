/* Host build: FreeRTOS.h includes newlib's <reent.h>, which glibc does not have. */
#ifndef EMU_REENT_H
#define EMU_REENT_H
struct _reent { int _errno; };
#endif
