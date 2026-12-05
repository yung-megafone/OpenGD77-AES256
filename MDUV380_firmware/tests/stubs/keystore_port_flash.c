/* Host-test key store port on top of a test's own SPI_Flash_read/SPI_Flash_write fake (tests that link
 * dmr_aes_hook.c). Build those tests with -DKS_FLASH_BASE inside their fake flash, e.g. 0xF0000. */
#include "crypto/keystore.h"
#include "crypto/dmr_aes.h"
#include "hardware/SPI_Flash.h"
#include <string.h>

uint8_t ks_test_uid[12] = { 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88, 0x99, 0xAA, 0xBB, 0xCC };

int ks_port_read(uint32_t addr, uint8_t *buf, int n) { return SPI_Flash_read(addr, buf, n) ? 1 : 0; }

int ks_port_erase_sector(uint32_t addr)
{
	static uint8_t ff[KS_SECTOR_BYTES];
	memset(ff, 0xFF, sizeof ff);
	return SPI_Flash_write(addr, ff, KS_SECTOR_BYTES) ? 1 : 0;
}

int ks_port_program_page(uint32_t addr, const uint8_t page[256]) { return SPI_Flash_write(addr, (uint8_t *)page, 256) ? 1 : 0; }
void ks_port_uid(uint8_t uid[12]) { memcpy(uid, ks_test_uid, 12); }
void ks_port_aes256_encrypt(const uint8_t key[32], uint8_t block[16]) { aes256_ecb_encrypt(key, block); }
