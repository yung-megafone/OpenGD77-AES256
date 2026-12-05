/* keystore_port.c — the key store's hardware hooks on the radio: SPI flash, chip ID, AES. */
#include "crypto/keystore.h"
#include "crypto/dmr_aes.h"
#include "hardware/SPI_Flash.h"
#include <string.h>

#define STM32F4_UID_ADDR 0x1FFF7A10u   /* 96-bit unique device ID (RM0090 39.1) */

/* The store sits near the 14 MB mark: on a smaller chip that address wraps onto the codeplug. The JEDEC
 * capacity byte is log2(bytes): 0x18 = 16 MB (W25Q128, every MD-UV380/390). Anything smaller: no store. */
static int chipBigEnough(void)
{
	return (flashChipPartNumber & 0xFFu) >= 0x18u;
}

int ks_port_read(uint32_t addr, uint8_t *buf, int n)
{
	return (chipBigEnough() && SPI_Flash_read(addr, buf, n)) ? 1 : 0;
}

int ks_port_erase_sector(uint32_t addr)
{
	return (chipBigEnough() && SPI_Flash_eraseSector(addr)) ? 1 : 0;
}

int ks_port_program_page(uint32_t addr, const uint8_t page[256])
{
	return (chipBigEnough() && SPI_Flash_writePage(addr, (uint8_t *)page)) ? 1 : 0;
}

void ks_port_uid(uint8_t uid[12])
{
	memcpy(uid, (const void *)STM32F4_UID_ADDR, 12);
}

void ks_port_aes256_encrypt(const uint8_t key[32], uint8_t block[16])
{
	aes256_ecb_encrypt(key, block);
}
