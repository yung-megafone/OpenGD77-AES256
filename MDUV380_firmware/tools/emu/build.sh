#!/bin/sh
# Build the display emulator: the firmware's own UI code compiled for this PC.
#   tools/emu/build.sh [PROFILE]     (default ym; output tools/emu/build/<profile>/opentyt-emu)
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
FW=$(cd "$HERE/../.." && pwd)
PROFILE=${1:-ym}
OUT="$HERE/build/$PROFILE"
mkdir -p "$OUT/obj"
cd "$FW"

# The Firmware info screen shows the build time: take it from the last commit, so shots only
# change when the code does.
export SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct 2>/dev/null || echo 0)}
FLAGS=$(make -s flags PROFILE="$PROFILE")
[ "$FLAGS" = none ] && FLAGS=""
DEFS="-DGITVERSION=$(git rev-parse --short HEAD 2>/dev/null || echo UNKNOWN) -DUSE_HAL_DRIVER -DSTM32F405xx \
 -DPLATFORM_MDUV380 -DPLATFORM_VARIANT_UV380_PLUS_10W -DNDEBUG -DENABLE_KEY_INJECTION -DOPENTYT_EMULATOR"
for f in $FLAGS; do DEFS="$DEFS -D$f"; done
INCS="-I$HERE/host -I. -ICore/Inc -IDrivers/CMSIS/Device/ST/STM32F4xx/Include -IDrivers/CMSIS/Include \
 -IDrivers/STM32F4xx_HAL_Driver/Inc -IMiddlewares/ST/STM32_USB_Device_Library/Class/CDC/Inc \
 -IMiddlewares/ST/STM32_USB_Device_Library/Core/Inc -IMiddlewares/Third_Party/FreeRTOS/Source/CMSIS_RTOS_V2 \
 -IMiddlewares/Third_Party/FreeRTOS/Source/include -IMiddlewares/Third_Party/FreeRTOS/Source/portable/GCC/ARM_CM4F \
 -IUSB_DEVICE/App -IUSB_DEVICE/Target -Iapplication/include"
# As arm-none-eabi: enums in the smallest type that holds them (the saved settings layout relies on
# it) and char unsigned (0xFF padding, the degree sign and other characters above 0x7F).
CFLAGS="-O0 -g -w -fshort-enums -funsigned-char -fno-common -include $HERE/host/emu_host.h $DEFS $INCS"

A=application/source
SRCS="$A/applicationMain.c $A/user_interface/*.c $A/io/*.c $A/hardware/HX8353E_display.c $A/hardware/EEPROM.c $A/hardware/radioHardwareInterface.c
 $A/crypto/*.c $A/interfaces/settingsStorage.c $A/interfaces/pit.c
 $(ls $A/functions/*.c | grep -v satellite.c)
 $HERE/host_platform.c $HERE/stubs_data.c $HERE/stubs_funcs.c"

# Rebuild everything when any source or header changed since the last build, or the flags did
# (a header change reaches many files, and the whole build takes seconds).
STAMP="$OUT/.stamp"
if [ -e "$STAMP" ] && [ "$(cat "$STAMP")" = "$CFLAGS" ] && [ -z "$EMU_LDFLAGS" ] && \
   [ -z "$(find application Core Drivers/CMSIS "$HERE" -newer "$STAMP" \( -name '*.[ch]' -o -name build.sh \) -print -quit)" ]; then
    exit 0
fi
objs=""
for f in $SRCS; do
    o="$OUT/obj/$(basename "$f" .c).o"
    gcc $CFLAGS -c "$f" -o "$o"
    objs="$objs $o"
done
gcc -o "$OUT/opentyt-emu" $objs -lpthread -lm $EMU_LDFLAGS
[ -z "$EMU_LDFLAGS" ] && printf '%s' "$CFLAGS" > "$STAMP"
echo "built $OUT/opentyt-emu (PROFILE=$PROFILE: ${FLAGS:-no feature flags})"
